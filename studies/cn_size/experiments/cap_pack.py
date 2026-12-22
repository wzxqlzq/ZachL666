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
assert digest(code / "experiments/cap_plan.md") == digest(run / "plan.md")
assert digest(run.parent / "001/SHA256SUMS") == meta["baseline_manifest"]
allmetrics = read("metrics")
assert len(allmetrics) == 10
for tag, parity in json.loads((run / "parity.json").read_text()).items():
    for k, r in parity.items():
        assert (
            digest((run if k == "selections.csv" else run / "accounts" / tag) / k)
            == r["sha256"]
        )
for p, cut in [("full", "2017"), ("2022+", "2022")]:
    t = [r for r in read("primary_trades") if r["period"] == p]
    by = {r["account"]: r for r in allmetrics if r["period"] == p}
    comparison = next(
        r for r in read("attribution") if r["account"] == "cap20" and r["period"] == p
    )
    for name in ["base", "cap20"]:
        z = by[name]
        x = [
            o for o in read("buy_audit") if o["account"] == name and o["signal"] >= cut
        ]
        assert len(x) == int(z["orders"])
        assert sum(o["state"] == "insufficient_cash" for o in x) == int(z["rejected"])
        if name == "cap20":
            assert all(
                int(o["requested0"]) * float(o["price"])
                <= float(o["equity"]) * 0.2 + 1e-7
                for o in x
            )
            crosses = [
                o for o in x if float(o["invested"]) > 0.2 * float(o["equity"]) + 1e-7
            ]
            assert len(crosses) == int(z["overcap"])
            assert sum(
                int(o["filled"]) * float(o["open"]) > float(o["equity"]) * 0.2 + 1e-7
                for o in crosses
            ) == int(z["open_over"])
        eq(fsum(float(r[name + "_pnl"]) for r in t), z["closed_pnl"])
        eq(fsum(float(z[k]) for k in ("open_pnl", "closed_pnl", "old_delta")), z["pnl"])
        for k in [30, 50, 100]:
            hit = next(
                w
                for w in read("winners")
                if w["period"] == p
                and w["account"] == name
                and int(w["threshold"]) == k
            )
            g = [
                r
                for r in t
                if float(r["peak_pct"]) >= k - 1e-9 and float(r[name + "_invested"]) > 0
            ]
            assert len(g) == int(hit["trades"])
            eq(fsum(float(r[name + "_contrib"]) for r in g), hit["contrib"])
    for kind, col in [("common", "resize_pp"), ("lost", "lost_pp"), ("new", "new_pp")]:
        eq(
            fsum(float(t0["change_pp"]) for t0 in t if t0["group"] == kind),
            comparison[col],
        )
    eq(
        float(by["cap20"]["cumulative"]) - float(by["base"]["cumulative"]),
        float(comparison["carry_pp"]) + fsum(float(r["change_pp"]) for r in t),
    )
assert (run / "README.md").is_file()
for f in [
    "experiments/common.py",
    "experiments/exposure.py",
    "experiments/metrics.py",
    "validation/cap_ledger.py",
    "strategies/entry_cap.py",
    "references/r4_v1.sha256",
    *[str(p.relative_to(code)) for p in sorted((code / "experiments").glob("cap_*"))],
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
for filename in ["README.md", "metrics.csv"]:
    shutil.copyfile(run / filename, out / filename)
    assert digest(run / filename) == digest(out / filename)
print(len(checks), "verified files", pack, pack.stat().st_size)
