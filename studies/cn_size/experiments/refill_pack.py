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
assert digest(code / "experiments/refill_plan.md") == digest(run / "plan.md")
assert digest(run.parent / "004/SHA256SUMS") == meta["prior"]
allmetrics = read("metrics")
assert len(allmetrics) == 10
for key, v in json.loads((run / "parity.json").read_text()).items():
    assert digest(run / key) == v == digest(run.parent / "004" / key)
assert (run / "README.md").is_file() and (run / "reconciliation.xlsx").is_file()
for tag in ["base", "refill"]:
    actual = read("accounts/" + tag + "/orders")
    summary = json.loads((run / "accounts" / tag / "summary.json").read_text())
    m = next(z for z in allmetrics if z["account"] == tag and z["period"] == "full")
    for key, alt in [
        ("annual", "annualized_pct"),
        ("sharpe", "sharpe"),
        ("dd", "max_drawdown_pct"),
        ("end", "final_equity"),
        ("commissions", "commission"),
    ]:
        eq(m[key], summary[alt])
    eq(fsum(float(x["commission"]) for x in actual), summary["commission"])
    adds = [t for t in actual if t["side"] == "ADD" and t["status"] == "FILLED"]
    assert len(adds) == int(m["additions"])
    if tag == "refill":
        canonical = sorted(
            (r["time"][:10], r["symbol"], int(r["filled"])) for r in adds
        )
        assert canonical == [
            (r["date"], r["symbol"], int(r["shares"])) for r in read("fills")
        ]
        assert canonical == [
            (r["date"], r["symbol"], int(r["shares"])) for r in read("additions")
        ]
        assert len(read("unfilled")) + len(adds) == int(m["partial"])
        assert len(read("attempts")) == int(m["attempts"])
for row in read("attribution"):
    eq(
        fsum(
            float(row[k])
            for k in ("common_first_pp", "new_first_pp", "lost_first_pp", "add_pp")
        ),
        row["diff_pp"],
    )
    eq(float(row["first_pnl_diff"]) + float(row["add_pnl"]), row["pnl_delta"])
for f in [
    "experiments/common.py",
    "experiments/exposure.py",
    "experiments/metrics.py",
    "references/r4_v1.sha256",
    *[
        str(p.relative_to(code))
        for p in sorted((code / "experiments").glob("refill_*"))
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
    "additions.csv",
    "reconciliation.xlsx",
]:
    shutil.copyfile(run / filename, out / filename)
    assert digest(run / filename) == digest(out / filename)
print(len(checks), "verified files", pack, pack.stat().st_size)
