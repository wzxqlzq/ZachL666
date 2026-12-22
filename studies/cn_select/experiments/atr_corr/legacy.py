from pathlib import Path
import os
import hashlib
import csv

root = Path(os.environ["CN_RUN"])
p = Path("results/cn_select/015/output/add_fills.csv")
with p.open("rb") as fh:
    assert hashlib.file_digest(fh, "sha256").hexdigest() == next(
        h.split()[0]
        for h in (root / "input/015.sha256").read_text().splitlines()
        if h.endswith("  output/add_fills.csv")
    )
with (
    p.open(encoding="utf-8-sig") as f,
    (root / "legacy_C.csv").open("x", encoding="utf-8-sig", newline="") as g,
):
    data = csv.DictReader(f)
    out = csv.DictWriter(g, fieldnames=data.fieldnames)
    out.writeheader()
    for row in data:
        if row["arm"] == "C" and row["fund"] == "finite":
            out.writerow(row)
