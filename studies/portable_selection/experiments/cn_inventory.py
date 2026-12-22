"""Read-only inventory of mainland inputs for the user's weekly screen."""

import sys
import os
from pathlib import Path
import duckdb
from studies.manage import digest
from .common import DB_SHA, guard, dump, load


def inventory(root, db, offline, rights):
    guard(root)
    assert digest(db) == DB_SHA and db.parent.parent == offline
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "threads": 1,
            "temp_directory": os.environ["TMPDIR"],
            "memory_limit": "100MB",
        },
    ) as con:
        info = con.execute(
            "select table_name, string_agg(column_name) from information_schema.columns group by 1"
        ).fetchall()
        print(info)
        print(
            con.execute(
                "select * from bars where close>0 and trade_date>=date '2017-01-03' limit 2"
            ).fetchall()
        )
        q = con.execute(
            "describe select * from read_parquet(?)",
            [str(offline / "cn_traded_raw.parquet")],
        ).fetchall()
        print(q)
    report = load(rights / "bonus_001.json")["data"][0]
    print(report)
    dump(
        root / "inventory.json", dict(tables=info, parquet=q, report=report, db=DB_SHA)
    )


if __name__ == "__main__":
    inventory(*map(Path, sys.argv[1:]))
