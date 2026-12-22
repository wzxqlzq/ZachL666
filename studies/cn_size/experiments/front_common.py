"""I/O for a single immutable version of the R4_long research inputs."""

import csv
import gzip
import json

from common import CODE, ROOT, args, history, setup, sha

PIN = "3f382671cf76fef2ea11f37b872411883d5f928858ac0eae01cf4eeca69a8680"
PLAN = "0027b085cac771adf9793b2eeb599f1efd0117e454a72657dc08004499f45b74"
GROUPS = [("UE", "LE", "UT", "LT"), ("UH", "LH", "UK", "LK"), ("UB", "LB", "US")]
TAGS = sum(GROUPS, ())
PARTS = dict(
    E=[5, 5, 5, 5], T=[8, 6, 4, 2], H=[10, 5, 3, 2], K=[12, 4, 2, 2], B=[15, 5], S=[20]
)


def data():
    a = args()
    prior = a.run.parent / "009"
    assert sha(prior / "SHA256SUMS") == PIN
    assert sha(a.run / "plan.md") == sha(CODE / "experiments/front_plan.md") == PLAN
    assert "Verified all" in (a.run / "datasets.log").read_text()
    hashes = {l[66:]: l[:64] for l in (prior / "SHA256SUMS").read_text().splitlines()}
    for name in ("common.py", "exposure.py", "metrics.py"):
        assert sha(CODE / "experiments" / name) == hashes["code/experiments/" + name]
    for name in (
        "inputs.json",
        "selections.csv",
        "add_fills.csv",
        "accounts/R025_C050/equity_curve.csv",
        "accounts/R025_C050/orders.csv",
    ):
        assert sha(prior / name) == hashes[name]
    assert sha(a.ref / "selections.csv") == hashes["selections.csv"]
    old = json.loads((prior / "inputs.json").read_text())
    for k, v in old["engine"].items():
        assert sha(ROOT / k) == v
    cfg, m, ts, plan = setup(a)
    assert set(m.lots.values()) == {100}
    h = history(a, cfg, m, plan)
    return a, h, plan, ts


def savegz(path, rows):
    with gzip.open(path, "xt", encoding="utf-8-sig", newline="", compresslevel=3) as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def loadgz(path):
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))
