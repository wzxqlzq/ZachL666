"""Copy only small frozen inputs from verified 015, filter industry by names and dates, retain blanks."""

import csv
import shutil
import hashlib
import json
import os
import duckdb
import re
from pathlib import Path

root = Path(os.environ["CN_RUN"])
data = Path(os.environ["CN_DATA"])
src = Path("results/cn_select/015")
dst = root / "input"
dst.mkdir()


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


for line in (src / "SHA256SUMS").read_text().splitlines():
    h, p = line.split(maxsplit=1)
    assert sha(src / p) == h, p
shutil.copyfile(src / "SHA256SUMS", dst / "015.sha256")
for rel in ("inputs.json", "events.csv", "control_trials.csv", "books.csv"):
    shutil.copyfile(src / "input" / rel, dst / rel)
shutil.copytree(src / "input/schedules", dst / "schedules")
shutil.copyfile(src / "output/summary.csv", dst / "summary015.csv")
names = set()
for path in (dst / "schedules").glob("*.csv"):
    for r in csv.DictReader(path.open(encoding="utf-8-sig")):
        names.update(r["symbols"].split(","))
assert len(names) == 199
p = Path("research_data/offline_20261217/cn/ashare_pit.duckdb")
assert (
    sha(p)
    == json.loads((data / "inputs.json").read_text())["offline"]["cn/ashare_pit.duckdb"]
    == (root / "source_check.log").read_text().splitlines()[0]
)
with (
    duckdb.connect(
        str(p), read_only=True, config={"threads": 1, "memory_limit": "96MB"}
    ) as db,
    (dst / "industry.csv").open("w", encoding="utf-8-sig", newline="") as fh,
):
    out = csv.writer(fh)
    out.writerow(["snap_date", "symbol", "code", "label"])
    q = db.execute(
        """select snap_date, symbol||'.'||exchange as ticker,trim(industry) from industry join security_master using(security_id)
        where snap_date>='2016-10-01' and symbol||'.'||exchange in (select unnest(?)) order by 1,2""",
        [sorted(names)],
    )
    seen = set()
    codes = set()
    while part := q.fetchmany(3000):
        for d, s, t in part:
            assert (d, s) not in seen
            seen.add((d, s))
            code = t[:3] if t and re.match("^[A-Z][0-9]{2}", t) else ""
            out.writerow((d, s, code, t))
            codes.add(code)
print(
    "015 checked. Industry rows/names/months/codes",
    len(seen),
    len({s for d, s in seen}),
    len({d for d, s in seen}),
    sorted(codes),
)
(root / "snapshot.json").write_text(
    json.dumps(
        {
            str(p.relative_to(root)): sha(p)
            for p in sorted(dst.rglob("*"))
            if p.is_file()
        },
        indent=2,
    )
)
