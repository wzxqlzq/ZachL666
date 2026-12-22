"""Cross-check the primary comparison, then create a small sealed report and evidence bundle."""

import csv
import gzip
import hashlib
import json
import shutil
import sys
from math import fsum, isclose, sqrt
from pathlib import Path
from statistics import mean, stdev
from zipfile import ZIP_DEFLATED, ZipFile

from studies.manage import digest, verify

root = Path.cwd()
run = Path(sys.argv[1]).resolve()
assert run.parent == root / "results/cn_size" and run.name.isdecimal()
code = root / "studies/cn_size"
out = Path("/mnt/data/cn_size") / run.name
assert not out.exists()


def read(n):
    with (run / (n + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def eq(x, y):
    assert isclose(float(x), float(y), abs_tol=1e-6), (x, y)


meta = json.loads((run / "inputs.json").read_text())
assert verify("cn_size") == json.loads((run / "run.json").read_text())["references"]

for path, v in meta["inputs"].items():
    assert digest(Path(path)) == v
assert digest(run.parent / "009/SHA256SUMS") == meta["prior"]
assert digest(code / "experiments/front_plan.md") == digest(run / "plan.md")
assert digest(run / "selections.csv") == digest(
    run.parent / "reference/r4_v1/selections.csv"
)
prev = json.loads((run.parent / "009/inputs.json").read_text())
assert all(digest(Path(k)) == v for k, v in prev["engine"].items())


def gz(p):
    with gzip.open(run / p, "rt", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


summary = read("summary")
fills = read("add_fills")
checks = sum(
    (json.loads((run / f"verified{i}.json").read_text()) for i in range(3)), []
)
assert (
    list(summary[0]) == "scheme period opening closing annual sharpe drawdown".split()
)
assert list(fills[0]) == "scheme date symbol layer shares".split()
tags = "UE LE UT LT UH LH UK LK UB LB US".split()
assert [x["scheme"] for x in checks] == tags
assert len(summary) == 22 and {(r["scheme"], r["period"]) for r in summary} == {
    (tag, p) for tag in tags for p in ("all", "post")
}
assert len(fills) == sum(x["added"] for x in checks)
assert len({(r["scheme"], r["date"], r["symbol"]) for r in fills}) == len(fills)
assert all(
    2 <= int(x["layer"]) <= 4 and int(x["shares"]) > 0 and int(x["shares"]) % 100 == 0
    for x in fills
)
assert [r["scheme"] for r in read("ranking")] == [
    x["scheme"]
    for x in sorted(summary, key=lambda x: -float(x["sharpe"]))
    if x["period"] == "all" and float(x["drawdown"]) >= -0.3
]
for a in checks:
    name = a["scheme"]
    assert a["abs_error"] < 0.0001
    orders = gz(name + "/orders.csv.gz")
    daily = gz(name + "/daily.csv.gz")
    layers = gz(name + "/layers.csv.gz")
    assert (
        len(orders) == a["orders"] and len(daily) == 2417 and len(layers) == a["buys"]
    )
    assert [
        (x["date"], x["symbol"], x["layer"], x["shares"])
        for x in fills
        if x["scheme"] == name
    ] == [
        (x["date"], x["symbol"], x["layer"], x["shares"])
        for x in orders
        if x["side"] == "ADD" and int(x["shares"])
    ]
    for period, n, field in [("all", 2417, "pnl"), ("post", 1200, "post")]:
        r = next(x for x in summary if x["scheme"] == name and x["period"] == period)
        opening = 1e7 if period == "all" else float(daily[-n - 1]["equity"])
        prev = peak = opening
        dd = 0
        returns = []
        for t in daily[-n:]:
            now = float(t["cash"]) + float(t["stock"])
            returns.append(now / prev - 1)
            peak = max(peak, now)
            dd = min(dd, now / peak - 1)
            prev = now
        eq(opening, r["opening"])
        eq(prev, r["closing"])
        eq(prev - opening, fsum(float(x[field]) for x in layers))
        for k, v in [
            ("annual", (prev / opening) ** (252 / n) - 1),
            ("drawdown", dd),
            ("sharpe", mean(returns) / stdev(returns) * sqrt(252)),
        ]:
            assert abs(v - float(r[k])) < 1e-10
assert (run / "README.md").stat().st_size > 0
for f in [
    "experiments/common.py",
    "experiments/exposure.py",
    "experiments/metrics.py",
    "references/r4_v1.sha256",
    *[str(p.relative_to(code)) for p in sorted((code / "experiments").glob("front_*"))],
]:
    dest = run / "code" / f
    dest.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(code / f, dest)
assert not (run / "SHA256SUMS").exists()
checks = {
    p.relative_to(run).as_posix(): digest(p)
    for p in sorted(run.rglob("*"))
    if p.is_file()
}
(run / "SHA256SUMS").write_text("".join(f"{v}  {k}\n" for k, v in checks.items()))
out.parent.mkdir(exist_ok=True)
out.mkdir()
pack = out / f"cn_size_{run.name}.zip"
with ZipFile(pack, "x", compression=ZIP_DEFLATED, compresslevel=6) as z:
    for fname in [*checks, "SHA256SUMS"]:
        z.write(run / fname, fname)
with ZipFile(pack) as z:
    assert z.testzip() is None
    for k, v in checks.items():
        with z.open(k) as src:
            assert hashlib.file_digest(src, "sha256").hexdigest() == v
for filename in [
    "README.md",
    "summary.csv",
    "add_fills.csv",
    "add_detail.csv",
    "exposure.csv",
    "levels.csv",
    "yearly.csv",
    "rolling.csv",
    "tails.csv",
    "paired.csv",
    "ranking.csv",
    "SHA256SUMS",
]:
    shutil.copyfile(run / filename, out / filename)
    assert digest(run / filename) == digest(out / filename)
print(len(checks), "verified files", pack, pack.stat().st_size)
