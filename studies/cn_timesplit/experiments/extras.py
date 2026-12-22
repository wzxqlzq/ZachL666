import sys
import duckdb
import os
from pathlib import Path
import numpy as np
from collections import Counter
from .base import guard, digest, dump, load, write, read, DBHASH, check

EARLY = "bfd058b69ca778c58318803567b8c0a30beb50ad75b53a657ececcd84e94a8a5"


def derive(s, days, bar, src):
    path = src / "cninfo" / (s + ".json")
    known = (
        {(x.get("除权日") or "")[:10]: x for x in load(path)} if path.exists() else {}
    )
    ts = np.flatnonzero(bar[:, 6])
    for j, i in zip(ts, ts[1:], strict=False):
        old, pc = int(bar[j, 3]) / 100, int(bar[i, 4]) / 100
        if pc == old or pc <= 0:
            continue
        d = days[i]
        h = known.get(d, {})
        bonus = (float(h.get("送股比例") or 0) + float(h.get("转增比例") or 0)) / 10
        cash = float(h.get("派息比例") or 0) / 10
        srcname = "cninfo"
        if not (cash or bonus) or abs((old - cash) / (1 + bonus) - pc) > 0.011:
            if pc > old:
                continue
            srcname = "proxy"
            bonus, cash = (
                (0.0, round(old - pc, 6)) if pc / old > 0.93 else (old / pc - 1, 0.0)
            )
        yield dict(
            symbol=s,
            record=days[j],
            ex=d,
            multiplier=pc / old,
            cash=cash,
            bonus=bonus,
            transfer=0,
            rights=0,
            price=0,
            payment=max(d, (h.get("派息日") or "")[:10]) if cash else "",
            listing=max(d, (h.get("股份到账日") or "")[:10]) if bonus else "",
            subscribe="",
            source=srcname,
        )


def run(root, ref, db, src, data, early):
    guard(root, ref)
    check(early, EARLY)
    base = load(early / "info.json")
    old = load(ref / "ledger/inputs.json")
    ext = load(ref / "weekly/catalog.json")
    assert (
        digest(data / "manifest.json") == old["manifest"]
        and digest(db) == base["db"] == DBHASH
    )
    stocks = base["symbols"]
    extras = sorted(set(stocks).difference(old["symbols"]) | set(ext["extra"]))
    print(len(stocks), len(extras))
    days = base["days"] + ext["days"][120:]
    assert days == sorted(set(days))
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "threads": 1,
            "memory_limit": "160MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    ) as con:
        ends = {
            s: str(d)
            for s, d in con.execute(
                "select symbol||'.'||exchange,delist_date from security_master where delist_date is not null"
            ).fetchall()
            if s in set(stocks) | set(extras)
        }
        con.execute("create temp table needed (s varchar,j integer)")
        con.executemany(
            "insert into needed values (?,?)", [(s, j) for j, s in enumerate(extras)]
        )
        q = con.execute("""with names as (select security_id,symbol||'.'||exchange as s from security_master),
  dates as (select calendar_date as trade_date,cast(row_number() over(order by calendar_date)-1 as int) i from trade_calendar where is_trading_day=1)
  select j,i,open,high,low,close,preclose,coalesce(isST,0) as isST,volume from bars join names using(security_id) join needed using(s) join dates using(trade_date)
  where trade_date>='2016-07-07' and tradestatus=1 and volume>0 and adjustflag='3'""").fetchnumpy()
    a = np.zeros((len(extras), len(ext["days"]), 7), np.float64)
    for k, f in enumerate(
        ["open", "high", "low", "close", "preclose", "isST", "volume"]
    ):
        a[q["j"], q["i"] - len(base["days"]) + 120, k] = np.rint(
            q[f] * (100 if k < 5 else 1)
        )
    del q
    print("late", a.shape, ends)
    aux = np.load(ref / "full/aux.npz")["aux"]
    for m, s in enumerate(ext["extra"]):
        w = a[extras.index(s)]
        good = w[:, 6] > 0
        assert np.allclose(w[good, 4] / 100, aux[m, good, 1]) and np.all(
            w[:, 6] == aux[m, :, 0]
        ), s
    np.savez_compressed(root / "more.npz", px=a)
    dump(root / "more.json", dict(names=extras, ends=ends))
    early_px = np.load(early / "early.npz")["px"]
    e = {}
    for i, s in enumerate(stocks):
        v = early_px[i]
        d = base["days"]
        if s in extras:
            v = np.vstack([v, a[extras.index(s), 120:]])
            d = days
        for x in derive(s, d, v, src):
            if x["ex"] < "2017" or s not in ext["need"]:
                e[s, x["ex"]] = x
    for file in (
        data / "cn_actions.csv",
        ref / "weekly/cn_actions.csv",
        ref / "live/events.csv",
    ):
        for x in read(file):
            if x["ex"] >= "2017":
                e[x["symbol"], x["ex"]] = x
    rows = [e[k] for k in sorted(e)]
    print(Counter(x["source"] for x in rows), len(rows))
    write(root / "cn_actions.csv", rows)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
