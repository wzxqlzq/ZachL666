"""Small frozen snapshot and compressed regression targets. Never modify 017."""

import os
import hashlib
import json
import shutil
from pathlib import Path

root = Path(os.environ["CN_RUN"])
old = Path("results/cn_select/017")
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
shutil.copyfile(old / "SHA256SUMS", dest / "017.sha256")
shutil.copytree(old / "input/schedules", dest / "schedules")
for key in ["R4_long", "TW8"]:
    shutil.copytree(
        old / "output" / key / "LB",
        dest / key,
        ignore=shutil.ignore_patterns("verified.csv"),
    )
earlier = Path("results/cn_select/012")
rankpath = "input/base_weekly.csv"
expected = {
    line.split(maxsplit=1)[1]: line.split()[0]
    for line in (earlier / "SHA256SUMS").read_text().splitlines()
}
assert sha(earlier / rankpath) == expected[rankpath]
shutil.copyfile(earlier / rankpath, root / rankpath)
shutil.copyfile(earlier / "SHA256SUMS", dest / "012.sha256")
for name in ["prices.npz", "prices.sha256"]:
    shutil.copyfile(old / name, root / name)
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
    "017 verified; frozen PIT, schedules, events, historical industry and LB control staged"
)
