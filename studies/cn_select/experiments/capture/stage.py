"""Verified same-study snapshots only. Stream one archived control at a time."""

from pathlib import Path
import csv
import json
import os
import hashlib
import shutil

root = Path(os.environ["CN_RUN"])
last = Path(os.environ["G"])
controls = Path(os.environ["H"])
src = root / "input"
src.mkdir()


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check(where):
    manifest = {
        k: v
        for v, k in (
            s.split(maxsplit=1) for s in (where / "SHA256SUMS").read_text().splitlines()
        )
    }
    for k, v in manifest.items():
        assert digest(where / k) == v, k
    print("Verified", where.name, len(manifest))
    return manifest


prior = check(last)
control = check(controls)
assert (
    digest(root / "plan.json")
    == (root / "registered.txt").read_text().splitlines()[1].split()[0]
)
for name in ["inputs.json", "base_candidates.csv", "books.csv"]:
    shutil.copyfile(last / "input" / name, src / name)
for name in ["summary.csv", "verification.json", "schedules"]:
    q = last / "output" / name
    if q.is_dir():
        shutil.copytree(q, src / q.name)
    else:
        shutil.copyfile(q, src / q.name)
shutil.copyfile(last / "SHA256SUMS", src / "008.sha256")
paths = {}
with (src / "control_entries.csv").open("x", newline="", encoding="utf-8-sig") as fp:
    w = csv.writer(fp)
    w.writerow(["fund", "trial", "symbol", "entry", "exit", "net_pct"])
    for i in range(1, 101):
        for fund, name in [
            ("finite", f"input/replay/{i}.csv"),
            ("unlimited", f"input/controls/random{i:03d}/trades.csv"),
        ]:
            paths[name] = control[name]
            with (controls / name).open(encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    w.writerow(
                        [
                            fund,
                            i,
                            r["symbol"],
                            r["entry_time"][:10],
                            r["exit_time"][:10],
                            r["return_pct"],
                        ]
                    )
(src / "006_refs.json").write_text(json.dumps(paths, indent=2))
print("Frozen 008 pool, three weekly schedules, 100 paired control ledgers.")
