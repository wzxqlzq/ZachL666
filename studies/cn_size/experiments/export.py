"""Seal a study with versioned code and a single independent export."""

import hashlib
import importlib.metadata
import json
import platform
import shutil
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from studies.manage import digest, verify

root = Path.cwd()
run = Path(sys.argv[1]).resolve()
assert run.parent == root / "results/cn_size" and run.name.isdecimal()
meta = json.loads((run / "run.json").read_text())
assert verify("cn_size") == meta["references"]
out = Path("/mnt/data/cn_size") / run.name
book = run / f"cn_size_{run.name}.xlsx"
assert not out.exists() and book.is_file() and (run / "README.md").is_file()
for log in ["datasets", "replay", "analyze", "verify", "report", "digest_run"]:
    assert (run / (log + ".log")).stat().st_size > 0
assert "Verified workbook" in (run / "report.log").read_text()
for path, value in json.loads((run / "inputs.json").read_text())["engine"].items():
    assert digest(Path(path)) == value
shutil.copytree(
    root / "studies/cn_size",
    run / "code",
    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
)
shutil.copytree(root / "results/cn_size/reference/r4_v1", run / "r4_v1")
(run / "environment.json").write_text(
    json.dumps(
        dict(
            python=sys.version,
            os=platform.platform(),
            versions={
                key: importlib.metadata.version(key)
                for key in ["numpy", "openpyxl", "duckdb"]
            },
            steps=[
                ".venv/bin/python studies/manage.py verify cn_size",
                ".venv/bin/python studies/manage.py new-run cn_size",
                "flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify",
                *[
                    f"bash studies/cn_size/experiments/step.sh {run} {p}"
                    for p in ("replay", "analyze", "verify", "report", "digest_run")
                ],
            ],
        ),
        indent=2,
    )
)
files = [p for p in sorted(run.rglob("*")) if p.is_file()]
assert all(p.stat().st_nlink == 1 and not p.is_symlink() for p in files)
checks = {p.relative_to(run).as_posix(): digest(p) for p in files}
(run / "SHA256SUMS").write_text("".join(f"{h}  {k}\n" for k, h in checks.items()))
out.parent.mkdir(exist_ok=True)
out.mkdir()
pack = out / (book.stem + "_replay.zip")
with ZipFile(pack, "x", compression=ZIP_DEFLATED, compresslevel=6) as z:
    for fname in [*checks, "SHA256SUMS"]:
        z.write(run / fname, fname)
with ZipFile(pack) as z:
    assert not z.testzip()
    for k, h in checks.items():
        with z.open(k) as src:
            assert hashlib.file_digest(src, "sha256").hexdigest() == h
for src in [book, run / "README.md", run / "metrics.csv", run / "winners.csv"]:
    dest = out / src.name
    shutil.copyfile(src, dest)
    assert digest(src) == digest(dest)
print("Verified", len(files), "files,", pack, pack.stat().st_size)
