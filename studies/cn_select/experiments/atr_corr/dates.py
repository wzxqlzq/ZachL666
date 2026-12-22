"""Check timing and coverage only, never load labels into research decisions."""

import duckdb

with duckdb.connect(
    "research_data/offline_20261217/cn/ashare_pit.duckdb",
    read_only=True,
    config={"threads": 1, "memory_limit": "96MB"},
) as db:
    print(
        db.execute(
            "select min(snap_date),max(snap_date),count(distinct snap_date),count(*),count(distinct security_id) from industry"
        ).fetchall()
    )
    for row in db.execute(
        "select snap_date,count(*),count(distinct security_id),count(industry),count(distinct industry) from industry group by 1 order by 1"
    ).fetchall():
        print(*row)
