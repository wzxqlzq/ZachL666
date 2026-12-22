"""Cross-check the primary comparison, then create a small sealed report and evidence bundle."""

import csv
import gzip
import hashlib
import json
import shutil
import sys
from collections import Counter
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
assert digest(code / "experiments/dual_plan.md") == digest(run / "plan.md")
assert digest(run.parent / "007/SHA256SUMS") == meta["prior"]


if (run / "snapshot.json").exists():
    snapshot = json.loads((run / "snapshot.json").read_text())
    for k, v in snapshot["files"].items():
        priorfile = "run.json" if k == "replay_run.json" else k
        assert digest(run / k) == v == digest(Path(snapshot["source"]) / priorfile)
    for name in ("matched.csv", "matched_detail.csv"):
        assert digest(run / name) == digest(Path(snapshot["source"]) / name)
allmetrics = read("summary")
verified = []
proof = {}
for i in range(2):
    verified.extend(json.loads((run / f"verified{i}.json").read_text()))
    proof.update(json.loads((run / f"replay{i}.json").read_text()))
assert len(verified) == 6 and len(allmetrics) == 12
assert set(proof) == set(meta["cases"]) == {a["account"] for a in verified}
assert {tag for tag, row in proof.items() if row["proof"]} == {
    "F0500L",
}
assert {(r["scheme"], r["period"]) for r in allmetrics} == {
    (k, p) for k in proof for p in ("full", "2022+")
}
listed = read("add_fills")
assert listed == [
    {k: r[k] for k in listed[0]}
    for r in read("buy_sizing")
    if r["side"] == "ADD" and int(r["shares"])
]
assert all(
    int(x["layer"]) in (2, 3, 4)
    and int(x["shares"]) > 0
    and int(x["shares"]) % 100 == 0
    for x in listed
)
assert len({(r["scheme"], r["date"], r["symbol"]) for r in listed}) == len(listed)
with gzip.open(run / "daily.csv.gz", "rt", encoding="utf-8-sig") as f:
    dates = Counter()
    for d in csv.DictReader(f):
        dates[d["scheme"]] += 1
        eq(float(d["stock_value"]) + float(d["cash"]), d["equity"])
        eq(max(-float(d["cash"]), 0), d["debt"])
        if int(d["names"]):
            eq(float(d["hhi"]) * float(d["effective"]), 1)
            assert float(d["effective"]) <= int(d["names"]) + 1e-7
assert dates == {k: 2417 for k in proof}
for audit in verified:
    tag = audit["account"]
    assert audit["days"] == 2417 and audit["max_abs_equity_error"] < 1e-4
    row = proof[tag]
    if row["proof"]:
        assert len(row["proof"]) == 8
        for k, v in row["proof"].items():
            f = run / k if k == "selections.csv" else run / "accounts" / tag / k
            assert digest(f) == v
    tr = read("accounts/" + tag + "/orders")
    assert len(tr) == audit["verified_orders"]
    cash = fsum(float(x["commission"]) for x in tr)
    eq(cash, audit["commission"])
    summary = json.loads((run / "accounts" / tag / "summary.json").read_text())
    m = next(z for z in allmetrics if z["scheme"] == tag and z["period"] == "full")
    for key, alt in [
        ("annual_pct", "annualized_pct"),
        ("sharpe", "sharpe"),
        ("max_drawdown_pct", "max_drawdown_pct"),
        ("final_equity", "final_equity"),
        ("commission", "commission"),
    ]:
        eq(m[key], summary[alt])
    eq(m["final_equity"], row["final"])
    actual = sorted(
        (r["time"][:10], r["symbol"], int(r["filled"]))
        for r in tr
        if r["side"] == "ADD" and r["status"] == "FILLED"
    )
    assert actual == [
        (r["date"], r["symbol"], int(r["shares"])) for r in listed if r["scheme"] == tag
    ]
    assert len(actual) == int(m["add_fills"]) == row["adds"]
    assert audit["eligible_buys"] == int(m["valid_buys"])
    assert audit["buy_fills"] == int(m["filled_buys"])
    assert [
        (x["date"], x["symbol"], x["layer"], x["shares"])
        for x in listed
        if x["scheme"] == tag
    ] == [
        (x["day"], x["symbol"], x["layer"], x["filled"])
        for x in read("accounts/" + tag + "/attempts")
        if int(x["filled"])
    ]
    if tag == "F0500L":
        with (run.parent / "007/summary.csv").open(encoding="utf-8-sig") as f:
            prior = [x for x in csv.DictReader(f) if x["scheme"] == tag]
        for old in prior:
            new = next(
                x
                for x in allmetrics
                if x["scheme"] == tag and x["period"] == old["period"]
            )
            for field in [
                "start_equity",
                "final_equity",
                "max_drawdown_pct",
                "sharpe",
                "annual_pct",
                "mean_holdings",
                "mean_effective",
                "usage_pct",
                "reject_pct",
                "add_fills",
                "pp1",
                "add_pp",
            ]:
                eq(new[field], old[field])
        assert (
            digest(run.parent / "007/summary.csv")
            == "127b6fe93463d3ffd581864e5b2e21067e64792ec0b74b1a210369ef1128f20f"
        )
for m in allmetrics:
    eq(sum(float(m["pp" + str(k)]) for k in range(1, 5)), m["return_pct"])
    eq(float(m["final_equity"]) - float(m["start_equity"]), m["net_pnl"])
assert (run / "README.md").stat().st_size > 0
for f in [
    "experiments/common.py",
    "experiments/diversification_replay.py",
    "experiments/diversification_audit.py",
    "experiments/diversification_stats.py",
    "experiments/exposure.py",
    "experiments/metrics.py",
    "references/r4_v1.sha256",
    *[str(p.relative_to(code)) for p in sorted((code / "experiments").glob("dual_*"))],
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
    "buy_sizing.csv",
    "constraints.csv",
    "atr_bands.csv",
    "layers.csv",
    "matched.csv",
    "stocks.csv",
    "daily.csv.gz",
    "dual.xlsx",
    "SHA256SUMS",
]:
    shutil.copyfile(run / filename, out / filename)
    assert digest(run / filename) == digest(out / filename)
print(len(checks), "verified files", pack, pack.stat().st_size)
