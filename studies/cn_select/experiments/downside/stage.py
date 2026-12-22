"""Freeze a minimal subset of the study's existing, hashed run 006."""

import csv
import json
import os
import hashlib
import shutil
from pathlib import Path

root = Path(os.environ["CN_RUN"])
old = Path(os.environ["H"])
src = root / "input"
src.mkdir()


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


register = (root / "registered.txt").read_text().splitlines()
assert sha(root / "plan.json") == register[1].split()[0]
manifest = {
    n: v
    for v, n in (
        r.split(maxsplit=1) for r in (old / "SHA256SUMS").read_text().splitlines()
    )
}
required = [
    "output/verification.json",
    "input/inputs.json",
    "output/books.csv",
    "output/summary.csv",
    "output/base_candidates.csv",
    "output/aligned.npz",
]
for key in ["R4_long", "TW8"]:
    required.append(f"output/schedules/{key}.csv")
    for f in ["finite", "unlimited"]:
        required.extend(
            f"output/{f}/{key}/{name}.csv"
            for name in ("signals", "trades", "orders", "equity_curve", "entitlements")
        )
for name in required:
    assert sha(old / name) == manifest[name], name
shutil.copyfile(old / "input/inputs.json", src / "inputs.json")
shutil.copyfile(old / "output/verification.json", src / "verification006.json")
assert (
    json.loads((src / "verification006.json").read_text())["controls_per_fund"] == 100
)
(src / "sha006.json").write_text(
    json.dumps({k: manifest[k] for k in required}, indent=2)
)


def subset(name, cols, accept):
    with (
        (old / "output" / name).open(encoding="utf-8-sig") as fp,
        (src / name).open("w", encoding="utf-8-sig", newline="") as dest,
    ):
        reader = csv.DictReader(fp)
        w = csv.DictWriter(
            dest, fieldnames=cols or reader.fieldnames, extrasaction="ignore"
        )
        w.writeheader()
        count = 0
        for q in reader:
            if accept(q):
                w.writerow(q)
                count += 1
    return count


assert (
    subset(
        "base_candidates.csv",
        "week asof symbol w4_rank base_cost prior60 recent20 wins20".split(),
        lambda q: True,
    )
    == 15300
)
assert (
    subset(
        "books.csv",
        "key fund period closed open low low_pct low_loss low_loss_pct mean_net_pct peak50 peak50_pct net50_pct loss_pct ret annual sharpe dd rate minimum".split(),
        lambda q: q["key"].startswith("random") and q["period"] in ("full", "2022+"),
    )
    == 400
)
assert (
    subset(
        "summary.csv",
        [],
        lambda q: (
            q["period"] in ("full", "2022+")
            and q["key"] in ("R4_long", "TW8", "random")
        ),
    )
    == 12
)
print(
    "006 record and schedule digests verified, 510x30 historical candidates, 100x2 control books."
)
