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
assert digest(code / "experiments/extreme_plan.md") == digest(run / "plan.md")
assert digest(run.parent / "002/SHA256SUMS") == meta["baseline_manifest"]
allmetrics = read("metrics")
assert len(allmetrics) == 6
tags = ["base", "cap20", "cap50"]
assert len(read("confidence")) == 40
assert len(json.loads((run / "ledger_check.json").read_text())) == 3
prior = run.parent / "003"
checks = {}
for tag in tags:
    for f in sorted((run / "accounts" / tag).iterdir()):
        path = f.relative_to(run)
        assert digest(prior / path) == digest(f)
        checks[str(path)] = digest(f)
for x in (
    "selections.csv",
    "confidence.csv",
    "plan.md",
    "case_summary.csv",
    "case_symbols.csv",
    "deals.csv",
    "matched.csv",
    "sources.csv",
    "destinations.csv",
):
    assert digest(prior / x) == digest(run / x)
    checks[x] = digest(run / x)
assert len(checks) == 27
for tag, parity in json.loads((run / "parity.json").read_text()).items():
    for k, r in parity.items():
        path = Path(k) if k == "selections.csv" else Path("accounts") / tag / k
        assert checks[str(path)] == r["sha256"] == digest(run.parent / "002" / path)
assert len(read("marginal")) == 5
for p, cut in (("full", "2017"), ("2022+", "2022")):
    by = {r["account"]: r for r in allmetrics if r["period"] == p}
    led = [o for o in read("buys") if o["signal"] >= cut]
    for name in tags:
        z = by[name]
        x = [r for r in led if r["account"] == name]
        eq(sum(r["state"] == "insufficient_cash" for r in x), z["rejected"])
        eq(sum(int(r["filled"]) > 0 for r in x), z["fills"])
        eq(len(x), z["orders"])
        eq(fsum(float(z[k]) for k in ["open_pnl", "closed_pnl", "old_delta"]), z["pnl"])
        eq(float(z["end"]) - float(z["start"]), z["pnl"])
        eq(
            sum(int(r["strict_int"]) for r in read("threshold") if r["signal"] >= cut),
            z["low_tech"],
        )
        if name == "cap50":
            eq(sum(int(t["effective_cut"]) for t in x), z["direct"])
            eq(
                sum(float(r["release"]) for r in read("marginal") if r["entry"] >= cut),
                z["kept_cost"],
            )
            assert all(
                int(t["requested0"]) == int(t["qty_floor"])
                and int(t["requested0"]) * float(t["price"])
                <= 0.50 * float(t["equity"]) + 1e-7
                for t in x
            )
            eq(
                sum(float(t["invested"]) > 0.5 * float(t["equity"]) for t in x),
                z["oversize"],
            )
        if name != "cap20":
            trades = [
                r
                for r in read("matched")
                if r["period"] == p and float(r[name + "_weight"]) > 0
            ]
            eq(fsum(float(t[name + "_pnl"]) for t in trades), z["closed_pnl"])
            for w in read("winners"):
                if w["account"] != name or w["period"] != p:
                    continue
                hits = [
                    t for t in trades if float(t["peak"]) >= int(w["threshold"]) - 1e-9
                ]
                eq(len(hits), w["trades"])
                eq(fsum(float(t[name + "_pp"]) for t in hits), w["contrib"])
    diff = next(
        r for r in read("attribution") if r["period"] == p and r["account"] == "cap50"
    )
    for k, c in [("common", "resize_pp"), ("new", "new_pp"), ("lost", "lost_pp")]:
        eq(
            fsum(
                float(r["diff_pp"])
                for r in read("matched")
                if r["period"] == p and r["group"] == k
            ),
            diff[c],
        )
    eq(
        fsum(float(diff[k]) for k in ["resize_pp", "new_pp", "lost_pp", "carry_pp"]),
        float(by["cap50"]["cumulative"]) - float(by["base"]["cumulative"]),
    )
assert not (run / "SHA256SUMS").exists()
assert (run / "README.md").stat().st_size > 0
with (run / "retry_match.json").open("x") as f:
    json.dump(
        {
            "compared_with": "003",
            "files": checks,
            "labels_sha256": digest(
                root / "research_data/pit_sources_20261216/hs300/2026-12-16.csv"
            ),
        },
        f,
        indent=2,
    )
for f in [
    "experiments/common.py",
    "experiments/cap_audit.py",
    "experiments/cap_replay.py",
    "experiments/exposure.py",
    "experiments/metrics.py",
    "validation/cap_ledger.py",
    "strategies/entry_cap.py",
    "references/r4_v1.sha256",
    *[
        str(p.relative_to(code))
        for p in sorted((code / "experiments").glob("extreme_*"))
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
for filename in ["README.md", "metrics.csv", "confidence.csv"]:
    shutil.copyfile(run / filename, out / filename)
    assert digest(run / filename) == digest(out / filename)
print(len(checks), "verified files", pack, pack.stat().st_size)
