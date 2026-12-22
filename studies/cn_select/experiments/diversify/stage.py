"""Verify the previous run, then copy immutable inputs for this study only."""

from pathlib import Path
import hashlib
import os
import shutil

src = Path("results/cn_select/014")
root = Path(os.environ["CN_RUN"])
dst = root / "input"
dst.mkdir()
for line in (src / "SHA256SUMS").read_text().splitlines():
    h, p = line.split(maxsplit=1)
    with (src / p).open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == h, p
shutil.copyfile(src / "SHA256SUMS", dst / "014.sha256")
for n in ["inputs.json", "events.csv", "books.csv", "control_trials.csv"]:
    shutil.copyfile(src / "input" / n, dst / n)
shutil.copytree(src / "input/schedules", dst / "schedules")
shutil.copyfile(src / "output/summary.csv", dst / "summary014.csv")
print("Verified all 014 files and staged two frozen schedules and prior context.")
