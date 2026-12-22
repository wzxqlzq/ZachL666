"""Cross-check the primary comparison, then create a small sealed report and evidence bundle."""

import csv
import hashlib
import json
import shutil
import sys
from math import fsum, isclose
from pathlib import Path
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
for path, v in meta["engine"].items():
    assert digest(Path(path)) == v
for path, v in meta["inputs"].items():
    assert digest(Path(path)) == v
assert digest(code / "experiments/ladder_plan.md") == digest(run / "plan.md")
assert digest(run.parent / "005/SHA256SUMS") == meta["prior"]

assert digest(run.parent / "001/SHA256SUMS") == meta["first"]
allmetrics = read("metrics")
verified = json.loads((run / "verified.json").read_text())
assert len(verified) == 8 and len(allmetrics) == 16
proof = json.loads((run / "parity.json").read_text())
assert set(proof) == {"A", "C0", "D0"}
listed = read("fills")
assert len(listed) == len(read("reconciliation"))
for audit in verified:
    tag = audit["account"]
    if tag in proof:
        for k, v in proof[tag].items():
            f = run / k if k == "selections.csv" else run / "accounts" / tag / k
            assert digest(f) == v
    tr = read("accounts/" + tag + "/orders")
    assert len(tr) == audit["verified_orders"]
    cash = fsum(float(x["commission"]) for x in tr)
    eq(cash, audit["commission"])
    summary = json.loads((run / "accounts" / tag / "summary.json").read_text())
    m = next(z for z in allmetrics if z["account"] == tag and z["period"] == "full")
    for key, alt in [
        ("annual", "annualized_pct"),
        ("sharpe", "sharpe"),
        ("dd", "max_drawdown_pct"),
        ("end", "final_equity"),
        ("fee", "commission"),
    ]:
        eq(m[key], summary[alt])
    actual = sorted(
        (r["time"][:10], r["symbol"], int(r["filled"]))
        for r in tr
        if r["side"] == "ADD" and r["status"] == "FILLED"
    )
    assert actual == [
        (r["date"], r["symbol"], int(r["shares"]))
        for r in listed
        if r["account"] == tag
    ]
    assert len(actual) == int(m["adds"])
for m in allmetrics:
    eq(sum(float(m["pp_" + str(k)]) for k in range(1, 5)), m["cumulative"])
    if m["account"] == "C_dyn":
        assert int(m["over1"]) == 0
assert (run / "README.md").stat().st_size > 0
for f in [
    "experiments/common.py",
    "experiments/exposure.py",
    "experiments/metrics.py",
    "references/r4_v1.sha256",
    *[
        str(p.relative_to(code))
        for p in sorted((code / "experiments").glob("ladder_*"))
    ],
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
    "metrics.csv",
    "fills.csv",
    "reconciliation.csv",
    "layers.csv",
    "comparisons.csv",
    "ladder.xlsx",
]:
    shutil.copyfile(run / filename, out / filename)
    assert digest(run / filename) == digest(out / filename)
print(len(checks), "verified files", pack, pack.stat().st_size)
