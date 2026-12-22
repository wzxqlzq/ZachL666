"""Check source identity, dated coverage and identifier consistency."""

from pathlib import Path
import os
import duckdb
import json
import hashlib

p = Path("research_data/offline_20261217/cn/ashare_pit.duckdb")
with p.open("rb") as f:
    sha = hashlib.file_digest(f, "sha256").hexdigest()
assert (
    sha
    == json.loads((Path(os.environ["CN_DATA"]) / "inputs.json").read_text())["offline"][
        "cn/ashare_pit.duckdb"
    ]
)
print(sha)
with duckdb.connect(
    str(p), read_only=True, config={"threads": 1, "memory_limit": "96MB"}
) as db:
    print(
        db.execute(
            "select exchange, min(symbol),max(symbol),count(distinct symbol),count(*) from security_master group by 1"
        ).fetchall()
    )
    print(
        db.execute(
            "select year(snap_date),count(distinct snap_date),count(distinct industry),min(industry),max(industry),sum(trim(industry)='') from industry where year(snap_date)>=2016 group by 1 order by 1"
        ).fetchall()
    )
    print(
        db.execute(
            "select security_id,snap_date,industry,exchange,symbol,baostock_code from industry join security_master using(security_id) where year(snap_date)=2017 order by 2,1 limit 6"
        ).fetchall()
    )
