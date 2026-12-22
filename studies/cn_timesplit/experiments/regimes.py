"""Only completed closes and dated CSI300 constituents enter opening risk decisions."""

import os
import sys
from pathlib import Path
from bisect import bisect_right
import numpy as np
from .base import REF, load, read, check, guard, write, dump, digest, DBHASH
from .walk import calendar, END


def stats(days, idx, counts, above, start="2016"):
    r = np.r_[np.nan, np.diff(idx) / idx[:-1]]
    vol = np.full(len(idx), np.nan)
    vol[20:] = np.lib.stride_tricks.sliding_window_view(r[1:], 20).std(
        1, ddof=1
    ) * np.sqrt(252)
    result = []
    for i, d in enumerate(days):
        if d < start:
            continue
        j = i - 1
        assert (
            j >= 272
            and counts[j] > 150
            and counts[j] <= 300
            and 0 <= above[j] <= counts[j]
        )
        ma = float(np.mean(idx[j - 199 : j + 1]))
        median = float(np.median(vol[j - 252 : j]))
        fraction = float(above[j] / counts[j])
        flags = dict(
            trend=int(idx[j] < ma),
            breadth=int(fraction < 0.50),
            vol=int(vol[j] > median),
        )
        assert days[j] < d and median > 0
        result.append(
            dict(
                day=d,
                asof=days[j],
                close=idx[j],
                ma200=ma,
                eligible=int(counts[j]),
                above=int(above[j]),
                ratio=fraction,
                vol20=vol[j],
                prior_median=median,
                **flags,
                bad=int(sum(flags.values()) >= 2),
            )
        )
    return result


def run(root, ref, data, early, db):
    import duckdb

    guard(root, ref)
    check(early, "bfd058b69ca778c58318803567b8c0a30beb50ad75b53a657ececcd84e94a8a5")
    assert (
        digest(db) == DBHASH
        and digest(data / "manifest.json")
        == load(REF / "ledger/inputs.json")["manifest"]
    )
    dates = load(early / "members.json")
    for row in read(data / "CN_membership.csv"):
        dates.setdefault(row["effective"], []).append(row["symbol"])
    ds = sorted(dates)
    days = calendar(early)
    names = sorted({x for f in dates.values() for x in f})
    keys = {s: i for i, s in enumerate(names)}
    use = np.zeros((len(names), len(days)), bool)
    for i, d in enumerate(days):
        snap = dates[ds[bisect_right(ds, d) - 1]]
        assert len(set(snap)) == 300
        use[[keys[s] for s in snap], i] = True
    con = duckdb.connect(
        str(db),
        read_only=True,
        config={
            "threads": 1,
            "memory_limit": "120MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    )
    index = con.execute(
        "select trade_date,close from index_daily where baostock_code='sh.000300' and trade_date<=? order by trade_date",
        [END],
    ).fetchall()
    assert [str(d) for d, c in index] == days, (
        len(index),
        len(days),
        index[0],
        index[-1],
    )
    idx = np.array([float(c) for d, c in index])
    assert idx.min() > 0
    con.execute("create temp table sym(s varchar,j integer)")
    con.executemany("insert into sym values (?,?)", list(keys.items()))
    con.execute("create temp table td(trade_date date,i integer)")
    con.executemany("insert into td values (?,?)", [(d, i) for i, d in enumerate(days)])
    returns = np.zeros(use.shape, dtype=float)
    for y in range(2010, 2027):
        z = con.execute(
            """with ids as (select j,security_id from security_master join sym on symbol||'.'||exchange=s)
          select j,i,close/preclose as f from bars join ids using(security_id) join td using(trade_date)
          where tradestatus=1 and volume>0 and adjustflag='3' and close>0 and preclose>0 and year(trade_date)=?""",
            [y],
        ).fetchnumpy()
        returns[z["j"], z["i"]] = z["f"]
    con.close()
    c = np.zeros(len(days), int)
    above = c.copy()
    for j, r in enumerate(returns):
        valid = np.flatnonzero(r > 0)
        if len(valid) < 50:
            continue
        adj = np.cumprod(r[valid])
        mean = np.lib.stride_tricks.sliding_window_view(adj, 50).mean(1)
        t = valid[49:]
        c[t] += use[j, t]
        above[t] += use[j, t] & (adj[49:] > mean)
    rows = stats(days, idx, c, above)
    assert len(rows) == len([d for d in days if d >= "2016"])
    write(root / "conditions.csv", rows)
    dump(
        root / "index.json",
        dict(
            days=days,
            close=idx.tolist(),
            counts=c.tolist(),
            above=above.tolist(),
            db=DBHASH,
        ),
    )
    print(
        len(rows),
        min(r["eligible"] for r in rows),
        {k: sum(r[k] for r in rows) for k in ("trend", "breadth", "vol", "bad")},
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
