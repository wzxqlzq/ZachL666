"""Copy only frozen same-study inputs after verifying the two private archives."""

import hashlib
import os
import shutil
from pathlib import Path

root = Path(os.environ["CN_RUN"])
src = root / "input"
src.mkdir()
p = Path("results/cn_select/011")
h = Path("results/cn_select/006")


def check(path):
    files = (path / "SHA256SUMS").read_text().splitlines()
    for line in files:
        val, n = line.split(maxsplit=1)
        with (path / n).open("rb") as f:
            assert hashlib.file_digest(f, "sha256").hexdigest() == val, n
    shutil.copyfile(path / "SHA256SUMS", src / (path.name + ".sha256"))
    print("Verified", path, len(files))


check(p)
check(h)
for n in ["inputs.json", "books.csv"]:
    shutil.copyfile(p / "input" / n, src / n)
(src / "schedules").mkdir()
for k in ["R4_long", "TW8"]:
    n = f"schedules/{k}.csv"
    shutil.copyfile(p / "input" / n, src / n)
for n in [
    "events.csv",
    "actual.csv",
    "capture.csv",
    "winner_fills.csv",
    "control_trials.csv",
    "verification.json",
]:
    shutil.copyfile(p / "output" / n, src / n)
shutil.copyfile(h / "output/base_weekly.csv", src / "base_weekly.csv")
print("Independent inputs staged")
