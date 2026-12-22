"""Publish an exclusive local export with checksums, verification and no links."""

import os
from pathlib import Path
import hashlib
import shutil
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(os.environ["CN_RUN"]).resolve()
dest = Path(os.environ["CN_EXPORT"]).resolve()
assert root.name == dest.name and root.parent.name == dest.parent.name == "cn_select"
assert (root / "output/checks.json").is_file()
assert not any(p.is_symlink() for p in root.rglob("*"))


def sha(p):
    with p.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


published = [
    "README.md",
    "REPRODUCE.md",
    "output/add_fills.csv",
    "output/summary.csv",
    "output/reductions.csv",
    "output/winners.csv",
    "output/pairs.csv",
    "output/exclude.csv",
    "output/rolling.csv",
]
for filename in published:
    assert (root / filename).is_file()
with (root / "SHA256SUMS").open("x") as fh:
    for q in sorted(root.rglob("*")):
        if q.is_file() and q != root / "SHA256SUMS":
            print(sha(q), q.relative_to(root), sep="  ", file=fh)
dest.mkdir(exist_ok=False)
for n in published:
    q = dest / Path(n).name
    shutil.copyfile(root / n, q)
    assert sha(q) == sha(root / n)
path = dest / f"Layers_cn_select_{root.name}.zip"
with ZipFile(path, "x", compression=ZIP_DEFLATED, compresslevel=4) as z:
    for q in sorted(root.rglob("*")):
        if q.is_file():
            z.write(
                q,
                q.relative_to(root.parent),
                compress_type=0 if q.suffix in (".gz", ".npz") else ZIP_DEFLATED,
            )
with ZipFile(path, "r") as z:
    names = z.namelist()
    assert len(names) == len(set(names))
    assert z.testzip() is None
    for line in z.read(root.name + "/SHA256SUMS").decode().splitlines():
        h, relative = line.split(maxsplit=1)
        with z.open(root.name + "/" + relative) as fh:
            assert hashlib.file_digest(fh, "sha256").hexdigest() == h
usage = sum(
    p.stat().st_size
    for folder in (root, dest)
    for p in folder.rglob("*")
    if p.is_file()
)
assert usage < 90000000
print("Checked", len(names), "members, bytes incl separate exports", usage, sha(path))
