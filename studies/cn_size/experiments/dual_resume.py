"""Resume only the 008 publication phase, snapshot the six previously verified books by digest."""

import hashlib
import json
import shutil
import sys
from pathlib import Path


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


out = Path(sys.argv[1]).resolve()
src = Path("/root/ZachL666/results/cn_size/008")
assert out.parent == src.parent and out.name.isdecimal() and int(out.name) > 8
assert {p.name for p in out.iterdir()} == {"run.json"}
a, b = [json.loads((r / "run.json").read_text()) for r in [src, out]]
assert a["references"] == b["references"] and a["git_head"] == b["git_head"]
assert (
    sha(src / "summary.csv")
    == "f904dee89bb147da02934043f970b6e30d53752565968f93a6619f4ff06f26e4"
)
assert (
    sha(src / "add_fills.csv")
    == "f9ecb081b333b45a3942712de12bfcefe8b79252a31f97f7dc5e19e866a7d7e6"
)
assert "verified all" in (src / "book-0.log").read_text()
assert "TypeError" in (src / "report-0.log").read_text()
assert (
    len(
        [
            x
            for i in range(2)
            for x in json.loads((src / f"verified{i}.json").read_text())
        ]
    )
    == 6
)
files = {}
for p in sorted(src.rglob("*")):
    if not p.is_file() or p.name in {
        "matched.csv",
        "matched_detail.csv",
        "report-0.log",
    }:
        continue
    assert not p.is_symlink()
    k = p.relative_to(src).as_posix()
    if k == "run.json":
        k = "replay_run.json"
    dest = out / k
    dest.parent.mkdir(exist_ok=True, parents=True)
    assert not dest.exists()
    files[k] = sha(p)
    shutil.copyfile(p, dest)
    assert files[k] == sha(dest)
with (out / "snapshot.json").open("x") as f:
    json.dump(
        dict(
            source=str(src),
            scope="Verified replay, independent audit, aggregates and workbook before report formatting",
            files=files,
        ),
        f,
        indent=2,
    )
print("Verified", len(files), "inputs")
