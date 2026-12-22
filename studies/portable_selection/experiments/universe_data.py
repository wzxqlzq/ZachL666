"""Point-in-time floating market capitalization and traded value. No index filter."""

import os
import sys
from pathlib import Path
import duckdb
import numpy as np
from studies.manage import digest
from .common import DB_SHA, guard, load, dump, write, seal
from .panel import SOURCE
from .compare import PIN
from .screen_cap import MARKET


def ordinal(x):
    result = np.zeros(x.shape, "uint16")
    ids = np.flatnonzero(x > 0)
    result[ids[np.argsort(-x[ids], kind="stable")]] = np.arange(1, len(ids) + 1)
    return result


def factors(size, amt, cap, i, w):
    s = size[i - 250 : i]
    n = np.count_nonzero(s, axis=0)
    m = cap[w - 51 : w + 1] if w >= 51 else cap[: w + 1]
    count = np.count_nonzero(m, axis=0)
    out = dict(
        f250=s.sum(0) / n.clip(1),
        f60=s[-60:].sum(0) / np.count_nonzero(s[-60:], axis=0).clip(1),
        now=s[-1],
        total=m.sum(0) / count.clip(1),
        spot=cap[w],
    )
    out.update({f"a{b}": amt[i - b : i].mean(0) for b in [60, 120, 250]})
    return n, count, {k: ordinal(v) for k, v in out.items()}


def setup(root, storage, db):
    guard(root)
    assert (
        digest(db) == DB_SHA
        and seal(storage / "001") == SOURCE
        and seal(storage / "002") == PIN
        and seal(storage / "023") == MARKET
    )
    meta = load(storage / "001/source_data.json")
    with np.load(storage / "002/WIDE.npz") as z:
        starts = z["starts"]
        eligible = z["all_eligible"]
    with np.load(storage / "023/market.npz") as z:
        cap = z["cap"]
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "threads": 1,
            "memory_limit": "125MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    ) as con:
        d = [
            str(x[0])
            for x in con.execute(
                "select calendar_date from trade_calendar where calendar_date between '2015-10-01' and '2026-09-24' and is_trading_day=1 order by 1"
            ).fetchall()
        ]
        names = [
            x[0]
            for x in con.execute(
                "select symbol||'.'||exchange as ticker from security_master order by ticker"
            ).fetchall()
        ]
        begin = d.index(meta["days"][0])
        assert (
            names == meta["names"]
            and d[begin:] == meta["days"]
            and begin + starts[0] >= 250
        )
        size = np.zeros((len(d), len(names)))
        amt = np.zeros_like(size)
        missing = 0
        for yr in range(2015, 2027):
            q = con.execute(
                """with symbols as (select security_id, cast(row_number() over(order by symbol||'.'||exchange)-1 as int) j from security_master),
            sessions as (select calendar_date as trade_date, cast(row_number() over(order by calendar_date)-1 as int) i from trade_calendar where is_trading_day=1 and calendar_date between ?::date and ?::date)
            select i,j,coalesce(amount,0) amount,case when turn>0 then close*volume*100./turn else 0 end floatcap from bars join sessions using(trade_date) join symbols using(security_id)
            where tradestatus=1 and volume>0 and adjustflag='3' and trade_date between ?::date and ?::date""",
                [d[0], d[-1], f"{yr}-01-01", f"{yr}-12-31"],
            ).fetchnumpy()
            i, j = q["i"], q["j"]
            amt[i, j] = q["amount"]
            size[i, j] = q["floatcap"]
            missing += int(np.sum(q["floatcap"] <= 0))
            print(yr, len(i), missing)
            del q, i, j
    size = np.asarray(size)
    assert np.isfinite(size).all() and np.min(size) >= 0
    b = np.load(storage / "001/cash.npy", mmap_mode="r")
    for i in range(0, len(b), 200):
        assert np.array_equal(amt[begin + i : begin + i + 200], b[i : i + 200]["amt"])
    del b
    packs = {}
    audit = []
    ended = np.array([bool(x) and x <= d[-1] for x in meta["ended"]])
    for w, t in enumerate(starts):
        k = t + begin
        n, c, ranks = factors(size, amt, cap, k, w)
        for key, v in dict(count=n, capcount=c, **ranks).items():
            if key not in packs:
                packs[key] = np.zeros_like(eligible, "uint16")
            packs[key][w] = v
        filt = eligible[w]
        sample = (cap[w] > 0) & (size[k - 1] > 0)
        ratio = size[k - 1, sample] / cap[w, sample]
        audit.append(
            dict(
                week=d[k],
                asof=d[k - 1],
                first=d[k - 250],
                universe=int(filt.sum()),
                valid=int((filt & (n >= 200)).sum()),
                now=int((filt & (size[k - 1] > 0)).sum()),
                end_count=int((filt & ended).sum()),
                ended_with_float=int((filt & ended & (size[k - 1] > 0)).sum()),
                both=int(sample.sum()),
                above=int((ratio > 1.001).sum()),
                median=float(np.median(ratio)) if len(ratio) else "",
            )
        )
    write(root / "quality.csv", audit)
    np.savez_compressed(root / "ranks.npz", **packs)
    out = {
        k: sum(x[k] for x in audit)
        for k in [
            "universe",
            "valid",
            "now",
            "end_count",
            "ended_with_float",
            "both",
            "above",
        ]
    }
    dump(
        root / "details.json",
        dict(database=DB_SHA, ranked=PIN, cap=MARKET, missing_turn=missing, **out),
    )
    print(out)


if __name__ == "__main__":
    setup(*map(Path, sys.argv[1:]))
