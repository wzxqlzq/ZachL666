"""Read column metadata, never import current sector labels."""

from pathlib import Path
import os
import duckdb

data = Path(os.environ["CN_DATA"])
for p in sorted(data.glob("*.csv")):
    if "us_" not in p.name.lower():
        print(p.name, p.open(encoding="utf-8-sig").readline().strip())
with duckdb.connect(config={"threads": 1, "memory_limit": "64MB"}) as db:
    print(
        "CN.parquet",
        [
            r[0]
            for r in db.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)", [str(data / "CN.parquet")]
            ).fetchall()
        ],
    )
p = Path("research_data/offline_20261217/cn/ashare_pit.duckdb")
if p.exists():
    with duckdb.connect(
        str(p), read_only=True, config={"threads": 1, "memory_limit": "96MB"}
    ) as db:
        for name, cols in db.execute(
            "SELECT table_name,string_agg(column_name,',') FROM information_schema.columns GROUP BY 1 ORDER BY 1"
        ).fetchall():
            print(name, cols)
