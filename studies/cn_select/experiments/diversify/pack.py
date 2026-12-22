"""Publish an exclusive local export with checksums, verification and no links."""

import os
from pathlib import Path
import hashlib
import shutil
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(os.environ["CN_RUN"]).resolve()
dest = Path(os.environ["CN_EXPORT"]).resolve()
assert root.name == dest.name and root.parent.name == dest.parent.name == "cn_select"
assert (root / "output/verification.json").is_file()
assert not any(p.is_symlink() for p in root.rglob("*"))


def sha(p):
    with p.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


published = [
    "Risk.xlsx",
    "README.md",
    "REPRODUCE.md",
    "output/add_fills.csv",
    "output/summary.csv",
    "output/add_orders.csv",
    "output/winners.csv",
    "output/switches.csv",
]
for filename in published:
    assert (root / filename).is_file()
with (root / "SHA256SUMS").open("x") as fh:
    for q in sorted(root.rglob("*")):
        if q.is_file() and q != root / "SHA256SUMS":
            print(sha(q), q.relative_to(root), sep="  ", file=fh)
dest.mkdir(exist_ok=False)
for n in published:
    q = dest / (
        {
            "output/add_fills.csv": "Risk_fills.csv",
            "output/summary.csv": "Risk_summary.csv",
            "output/add_orders.csv": "Risk_orders.csv",
            "output/winners.csv": "Risk_winners.csv",
            "output/switches.csv": "Risk_switches.csv",
            "README.md": "Risk_Report.md",
            "REPRODUCE.md": "Risk_Methods.md",
        }.get(n, n)
    )
    shutil.copyfile(root / n, q)
    assert sha(q) == sha(root / n)
path = dest / f"Risk_cn_select_{root.name}.zip"
with ZipFile(path, "x", compression=ZIP_DEFLATED, compresslevel=4) as z:
    for q in sorted(root.rglob("*")):
        if q.is_file():
            z.write(q, q.relative_to(root.parent))
with ZipFile(path, "r") as z:
    names = z.namelist()
    assert len(names) == len(set(names))
    assert z.testzip() is None
    for line in z.read(root.name + "/SHA256SUMS").decode().splitlines():
        h, relative = line.split(maxsplit=1)
        with z.open(root.name + "/" + relative) as fh:
            assert hashlib.file_digest(fh, "sha256").hexdigest() == h
print("Checked", len(names), "members.", sha(path))
