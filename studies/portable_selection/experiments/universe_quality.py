"""Independently rebuild all semiannual float selections and bound weekly anomalies."""

import os
import sys
from pathlib import Path
import duckdb
import numpy as np
from studies.manage import digest
from .common import guard, read, seal, DB_SHA, write
from .compare import PIN
from .screen_cap import MARKET
from .universe_lists import FEATURES

BOOK = "883d44abd3e6ad6a14b1cee92bf83bec732650d88a520e9457503e5f19da563e"
TAPES = "eb08aa81145fb8f7452ae44d1f44a7d3147a446d3fc10a51f428c4e761f0e3c7"


def verify(root, storage, db):
    guard(root)
    assert digest(db) == DB_SHA
    for k, p in [("002", PIN), ("023", MARKET), ("032", FEATURES), ("034", BOOK)]:
        assert seal(storage / k) == p
    with np.load(storage / "002/WIDE.npz") as z:
        days = z["days"]
        names = z["names"]
        t = z["starts"]
        valid = z["all_eligible"]
    with np.load(storage / "023/market.npz") as z:
        cap = z["cap"]
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "memory_limit": "110MB",
            "threads": 1,
            "temp_directory": os.environ["TMPDIR"],
        },
    ) as con:
        dates = [
            str(q[0])
            for q in con.execute(
                "select calendar_date from trade_calendar where calendar_date between '2015-10-01' and '2026-09-24' and is_trading_day=1 order by 1"
            ).fetchall()
        ]
        size = np.zeros((len(dates), len(names)))
        cash = np.zeros_like(size)
        for year in range(2015, 2027):
            a = con.execute(
                """with names as (select security_id,rank() over(order by symbol||'.'||exchange)-1 as col from security_master),
            dates as (select calendar_date as trade_date,rank() over(order by calendar_date)-1 as row_id from trade_calendar where calendar_date between '2015-10-01' and '2026-09-24' and is_trading_day=1)
            select row_id,col,coalesce(amount,0) as money,case when turn>0 then close*volume*100/turn else 0 end as estimated from bars join dates using(trade_date) join names using(security_id)
            where adjustflag='3' and tradestatus=1 and volume>0 and trade_date between ?::date and ?::date""",
                [str(year) + "-01-01", str(year) + "-12-31"],
            ).fetchnumpy()
            cash[a["row_id"], a["col"]] = a["money"]
            size[a["row_id"], a["col"]] = a["estimated"]
            del a
    start = np.array([dates.index(days[j]) for j in t])
    current = size[start - 1]
    high = (cap > 0) & (current > 1.001 * cap)
    assert high.sum() == sum(int(x["above"]) for x in read(storage / "032/quality.csv"))
    plans = {
        x["week"]: set(x["members"].split(","))
        for x in read(storage / "034/reviews.csv")
        if x["universe"] == "F300"
    }
    picks = {
        x["week"]: set(x["selected"].split(","))
        for x in read(storage / "034/choices.csv")
        if x["universe"] == "L_F300"
    }
    checks = []
    touched = []
    for i, j in zip(*np.nonzero(high), strict=True):
        d = dates[start[i]]
        s = names[j]
        touched.append(
            dict(
                week=d,
                symbol=s,
                in_picks=int(s in picks[d]),
                ratio=current[i, j] / cap[i, j],
            )
        )
    for i, k in enumerate(start):
        d = dates[k]
        if d not in plans:
            continue
        a = size[k - 250 : k]
        n = (a > 0).sum(0)
        ids = np.flatnonzero(valid[i] & (n >= 200))
        amt = cash[k - 250 : k].sum(0)
        ids = ids[np.argsort(-amt[ids], kind="stable")[: (len(ids) + 1) // 2]]
        avg = a.sum(0) / np.maximum(n, 1)
        original = set(names[ids[np.argsort(-avg[ids], kind="stable")[:300]]])
        assert original == plans[d]
        which = (start <= k) & (start > k - 250)
        bias = np.where(high[which], current[which] - cap[which], 0).sum(0)
        revised = avg - bias / np.maximum(n, 1)
        corrected = set(names[ids[np.argsort(-revised[ids], kind="stable")[:300]]])
        checks.append(
            dict(
                week=d,
                checked=len(original),
                anomalous=int(high[which].sum()),
                affected_names=len(set(names[bias > 0]) & original),
                changed=len(original - corrected),
            )
        )
    write(root / "review_validation.csv", checks)
    write(root / "anomalies.csv", touched)
    print(
        "reviews / anomalies / affected selections / changes",
        len(checks),
        len(touched),
        sum(q["in_picks"] for q in touched),
        sum(q["changed"] for q in checks),
    )


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
