"""Make an immutable dense copy of traded bars, preserving delisted names."""

import duckdb
from pathlib import Path
import sys
import os
import numpy as np
from studies.manage import digest
from .common import read, dump, guard, DB_SHA, PIT_SHA, LIMIT, archive


def main(root, data, db, ref):
    guard(root)
    assert digest(db) == DB_SHA and digest(data / "manifest.json") == PIT_SHA
    picks, top = archive(ref)
    assert len(picks) == 510 and len(top) == 20400
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "memory_limit": "175MB",
            "threads": 1,
            "temp_directory": os.environ["TMPDIR"],
        },
    ) as con:
        sec = con.execute(
            "select symbol||'.'||exchange as s, list_date,delist_date,security_id from security_master order by s"
        ).fetchall()
        days = [
            str(d[0])
            for d in con.execute(
                """select calendar_date from trade_calendar where calendar_date between '2016-01-01' and '2026-09-24' and is_trading_day=1 order by 1"""
            ).fetchall()
        ]
        offset = days.index("2017-01-03") - 120
        assert offset >= 0
        days = days[offset:]
        assert days[120:] == [
            x["day"] for x in read(data / "CN_sessions.csv") if x["day"] <= LIMIT
        ]
        names = [r[0] for r in sec]
        print(len(days), len(sec), sorted({s[:3] for s in names}))
        assert len(set(names)) == len(sec) == 5559
        dtype = [(k, "i4") for k in "ohlcp"] + [("amt", "f8"), ("st", "u1")]
        raw = np.lib.format.open_memmap(
            root / "cash.npy", dtype=dtype, shape=(len(days), len(sec)), mode="w+"
        )
        print("market columns", raw.dtype, raw.nbytes)
        for yr in range(2016, 2027):
            d = con.execute(
                """with stocks as (select security_id,cast(row_number() over (order by symbol||'.'||exchange) - 1 as integer) j from security_master),
            dates as (select calendar_date as trade_date,cast(row_number() over (order by calendar_date) - 1 as integer) i from trade_calendar where is_trading_day=1 and calendar_date between ?::date and ?::date)
            select i,j,cast(round(open*100) as integer) as o, cast(round(high*100) as integer) as h,cast(round(low*100) as integer) as l,cast(round(close*100) as integer) as c,
            cast(round(coalesce(preclose,0)*100) as integer) as p,coalesce(amount,0) as amt, coalesce(isST,1) as st
            from bars join dates using(trade_date) join stocks using(security_id)
            where trade_date between ?::date and ?::date and adjustflag='3' and tradestatus=1 and volume>0""",
                [days[0], days[-1], str(yr) + "-01-01", str(yr) + "-12-31"],
            ).fetchnumpy()
            ix = d["i"], d["j"]
            assert not raw["c"][ix].any()
            for k in raw.dtype.names:
                if k in "ohlc":
                    assert d[k].min() > 0
                raw[k][ix] = d[k]
            print(yr, len(d["i"]))
            del d, ix
        raw.flush()
        n = int(np.count_nonzero(raw["c"]))
        print(
            "total bars",
            n,
            "no reference",
            np.count_nonzero((raw["c"] > 0) & (raw["p"] <= 0)),
        )
        dump(
            root / "source_data.json",
            dict(
                db=DB_SHA,
                pit=PIT_SHA,
                days=days,
                names=names,
                listed=[str(r[1] or "") for r in sec],
                ended=[str(r[2] or "") for r in sec],
                count=n,
                bars=digest(root / "cash.npy"),
            ),
        )


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
