import sys
import os
import duckdb
import datetime as dt
from pathlib import Path
from collections import defaultdict
from bisect import bisect_right
import numpy as np
from .base import read, write, dump, ROOT, check, guard, digest, DBHASH, mount


def members(root, src):
    dates = {}
    same = 0
    files = []
    for d in (
        check(
            ROOT / "001",
            "1648440e6f86f9e28dcc9166d237d4442c7c53ecfdb4a39c4319c1060dd0349d",
        ),
        check(
            ROOT / "002",
            "0116db382d9ba52fead45ef6e1f56e2b4709b2b26eed8bc83c0ba25138d2537c",
        ),
        src,
    ):
        files.extend(sorted(f for f in (d / "hs300").glob("*.csv") if f.name < "2017"))
    for f in files:
        rows = read(f)
        day = rows[0]["updateDate"]
        live = sorted(
            r["code"][3:] + (".SSE" if r["code"][:2] == "sh" else ".SZSE") for r in rows
        )
        assert len(set(live)) == len(rows) == 300 and all(
            r["updateDate"] == day and day <= f.stem for r in rows
        )
        if day in dates:
            assert live == dates[day]
            same += 1
        dates[day] = live
    dd = sorted(dates)
    diff = [
        (dt.date.fromisoformat(t) - dt.date.fromisoformat(s)).days
        for s, t in zip(dd, dd[1:], strict=False)
    ]
    print("dates overlap gaps", len(dd), same, max(diff), dd[0], dd[-1])
    assert same > 40 and max(diff) <= 16
    prev = None
    use = {}
    for d in dd:
        if prev != dates[d]:
            use[d] = dates[d]
        prev = dates[d]
    dump(root / "members.json", use)
    return use


def rank(x):
    _, i, n = np.unique(x, return_inverse=True, return_counts=True)
    return (np.cumsum(n) - 0.5 * (n - 1))[i]


def selection(a, r, rs, cap):
    order = np.argsort(np.argsort(a, axis=0, kind="stable"), axis=0, kind="stable") + 1
    out = {}
    for mode, weight in [("ref", 10), ("atr0", 0), ("atr8", 8), ("atr12", 12)]:
        top = np.argsort(order @ np.array([weight, 4, 4]), kind="stable")[:30]
        corr = cap._correlations(r[top])

        def choose(cost=None, lim=0.8, n=10, top=top, corr=corr):
            worst = np.full(30, -1.0)
            keep = np.ones(30, bool)
            picked = []
            for _ in range(n):
                allowed = keep & (worst <= lim)
                if not allowed.any():
                    allowed = keep & (worst == np.min(worst[keep]))
                j = (
                    np.flatnonzero(allowed)[0]
                    if cost is None
                    else int(np.argmin(np.where(allowed, cost, np.inf)))
                )
                picked.append(j)
                keep[j] = False
                worst = np.maximum(worst, corr[j])
            return top[picked]

        out[mode] = choose()
        if mode != "ref":
            continue
        out.update(
            corr70=choose(lim=0.7),
            corr90=choose(lim=0.9),
            n8=out["ref"][:8],
            n12=choose(n=12),
        )
        if rs is not None:
            v = rs[top]
            rr = rank(
                rank(-v[:, -1] / v[:, 0]) + rank(-(np.diff(v, axis=1) > 0).sum(1))
            )
            cost = np.arange(30) * 29 + 4 * (rr - 1)
            turn = (
                (v[:, 12] < v[:, 0])
                & (v[:, -1] > v[:, 12])
                & ((np.diff(v[:, -5:], axis=1) > 0).sum(1) >= 3)
            )
            out["D"] = choose(cost)
            out["F"] = choose(cost + 232 * ~turn)
    return out


def run(root, ref, db, src):
    guard(root, ref)
    mount()
    from cnfreeze.select import cap

    live = members(root, src)
    ii = sorted(live)
    assert digest(db) == DBHASH
    con = duckdb.connect(
        str(db),
        read_only=True,
        config={
            "threads": 1,
            "memory_limit": "150MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    )
    days = [
        str(x[0])
        for x in con.execute(
            "select calendar_date from trade_calendar where is_trading_day=1 and calendar_date<'2017-01-01' order by 1"
        ).fetchall()
    ]
    sessions = [dt.date.fromisoformat(x).isocalendar()[:2] for x in days]
    starts = np.array(
        [j for j in range(120, len(days)) if sessions[j] != sessions[j - 1]]
    )
    ix = {s: i for i, s in enumerate(days)}
    index = np.zeros(len(days))
    for d, c in con.execute(
        "select trade_date,close from index_daily where baostock_code='sh.000300' and trade_date<'2017-01-01'"
    ).fetchall():
        index[ix[str(d)]] = c
    assert index.min() > 0
    frame = "(select symbol||'.'||exchange as s,security_id,delist_date from security_master where list_date<'2017-01-01' and (delist_date is null or delist_date>='2010-01-01'))"
    master = con.execute(
        "select s,delist_date from " + frame + " order by s"
    ).fetchall()
    names = np.array([x[0] for x in master])
    ends = np.array([str(x[1] or "9999") for x in master])
    print("sessions", len(days), len(names), days[starts[0]])
    sh = (len(names), len(days))
    px = np.zeros((*sh, 7), np.uint64)
    amt = np.zeros(sh)
    value = np.zeros(sh)
    for y in range(2010, 2017):
        q = con.execute(f"""with symbols as (select security_id,cast(row_number() over(order by s)-1 as int) j from {frame}),
  d as (select calendar_date as trade_date,cast(row_number() over(order by calendar_date)-1 as int) i from trade_calendar where is_trading_day=1)
  select j,i,open,high,low,close,preclose,isST,volume,amount,turn from bars join symbols using(security_id) join d using(trade_date)
  where tradestatus=1 and volume>0 and year(trade_date)={y} and adjustflag='3'""").fetchnumpy()
        j, i = q["j"], q["i"]
        for col, f in enumerate(
            ["open", "high", "low", "close", "preclose", "isST", "volume"]
        ):
            vals = np.rint(q[f] * (100 if col < 5 else 1))
            assert vals.min() >= 0 and vals.max() < 2**53, (f, vals.max())
            px[j, i, col] = vals
        amt[j, i] = q["amount"]
        value[j, i] = np.divide(
            q["close"] * q["volume"] * 100,
            q["turn"],
            where=q["turn"] > 0,
            out=np.zeros(len(i)),
        )
        print(y, len(i))
        del q
    con.close()
    keep = {}
    cand = set()
    for t in starts:
        d = days[t]
        csi = set(live[ii[bisect_right(ii, d) - 1]])
        ok = (
            (px[:, t - 1, 6] > 0)
            & (px[:, t - 1, 5] == 0)
            & (ends > d)
            & (np.count_nonzero(px[:, :t, 6], axis=1) >= 100)
        )
        scope = {"CSI": np.flatnonzero(ok & np.isin(names, list(csi)))}
        if t >= 200:
            cycle = d[:4] + str(int(d[5:7]) > 6)
            if cycle != keep.get("cycle"):
                k = max(0, t - 250)
                count = (value[:, k:t] > 0).sum(1)
                size = value[:, k:t].sum(1) / count.clip(1)
                cash = amt[:, k:t].sum(1)
                ids = np.flatnonzero(ok & (count >= 200) & (cash > 0))
                ids = ids[np.argsort(-cash[ids], kind="stable")[: (len(ids) + 1) // 2]]
                held = ids[np.lexsort((ids, -size[ids]))[:300]]
                keep["cycle"] = cycle
                print("F300", d, len(held))
                assert len(held) == 300
            scope["F300"] = np.sort(held[ok[held]])
        cand.update(set(np.concatenate(list(scope.values()))))
        keep[t] = scope
    del amt, value
    lookup = defaultdict(list)
    for t in starts:
        for j in set(np.concatenate(list(keep[t].values()))):
            lookup[j].append(t)
    feats = {}
    ret = {}
    rel = {}
    for j, weeks in lookup.items():
        ts = np.flatnonzero(px[j, :, 6])
        b = px[j, ts, :5] / 100
        assert np.all(b[1:, 4] > 0), names[j]
        factor = np.cumprod(np.r_[1.0, b[1:, 4] / b[:-1, 3]])
        valid = np.flatnonzero(np.diff(ts) == 1) + 1
        out = np.full(len(days), np.nan)
        out[ts[valid]] = b[valid, 3] / b[valid, 4] - 1
        ret[j] = out
        ix100 = np.searchsorted(ts, np.array(weeks))[:, None] + np.arange(-100, 0)
        z = b[ix100, 1:4] / factor[ix100, None]
        points = cap.features(*[np.ascontiguousarray(x) for x in z.transpose(2, 0, 1)])
        rs = z[:, -81::5, 2] / index[ts[ix100[:, -81::5]]]
        for t, x, y in zip(weeks, points, rs, strict=True):
            feats[t, j] = x
            rel[t, j] = y
    out = []
    used = set()
    for t in starts:
        for pool, ids in keep[t].items():
            a = np.array([feats[t, j] for j in ids])
            r = np.array([ret[j][t - 60 : t] for j in ids])
            rs = np.array([rel[t, j] for j in ids]) if pool == "CSI" else None
            for k, picks in selection(a, r, rs, cap).items():
                symbols = names[ids[picks]]
                out.append(
                    dict(
                        universe=pool + "_" + k,
                        week=days[t],
                        asof=days[t - 1],
                        selected=",".join(symbols),
                    )
                )
                used.update(symbols)
    write(root / "choices.csv", out)
    dump(
        root / "info.json",
        dict(
            days=days, eligible=len(cand), n=len(used), symbols=sorted(used), db=DBHASH
        ),
    )
    print("picks", len(out), len(used))
    np.savez_compressed(
        root / "early.npz", px=px[np.flatnonzero(np.isin(names, sorted(used)))]
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
