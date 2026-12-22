"""Small frozen snapshot and compressed regression targets. Never modify 016."""

import os
import hashlib
import csv
import json
import shutil
import gzip
from pathlib import Path

root = Path(os.environ["CN_RUN"])
old = Path("results/cn_select/016")
dest = root / "input"
dest.mkdir()


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


for line in (old / "SHA256SUMS").read_text().splitlines():
    h, p = line.split(maxsplit=1)
    assert sha(old / p) == h, p
for name in ["inputs.json", "events.csv", "industry.csv", "control_trials.csv"]:
    shutil.copyfile(old / "input" / name, dest / name)
shutil.copyfile(old / "SHA256SUMS", dest / "016.sha256")
shutil.copytree(old / "input/schedules", dest / "schedules")
for key in ["R4_long", "TW8"]:
    with gzip.open(dest / (key + ".csv.gz"), "wt") as f:
        out = csv.writer(f)
        out.writerow(["date", "cash", "equity", "positions"])
        with (old / "output" / "finite" / "F" / key / "equity_curve.csv").open(
            encoding="utf-8-sig"
        ) as fh:
            for r in csv.DictReader(fh):
                out.writerow([r["time"][:10], r["cash"], r["equity"], r["positions"]])
with (dest / "legacy.csv").open("w") as f:
    out = csv.writer(f)
    out.writerow(["key", "day", "symbol", "level", "filled"])
    with (old / "output/add_fills.csv").open(encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if r["arm"] == "F":
                out.writerow(
                    [r[c] for c in ("key", "day", "symbol", "level", "filled")]
                )
inputs = json.loads((dest / "inputs.json").read_text())
data = Path(os.environ["CN_DATA"])
for path, field in [
    (data / "manifest.json", "pit"),
    (data / "CN.parquet", "cn_parquet"),
    (Path(os.environ["CN_BASE"]) / "manifest.json", "benchmark"),
]:
    assert sha(path) == inputs[field]
(root / "snapshot.json").write_text(
    json.dumps(
        {
            str(p.relative_to(root)): sha(p)
            for p in sorted(dest.rglob("*"))
            if p.is_file()
        },
        indent=2,
    )
)
print(
    "016 verified; frozen PIT, schedules, events, historical industry and F control staged"
)
