"""I/O for a single immutable version of the R4_long research inputs."""

import csv
import gzip
import json

from common import CODE, ROOT, args, history, setup, sha

PIN = "5abca62318f41f63f53ae7e178c935ae920073bcdc1dbc0ad5f93d576be2d756"
PLAN = "1329988bf95fd10d0eca34c2888fb5661b776e54ec68e2507628dca415104238"
CORE = tuple(f"G{i:04b}01" for i in range(16))
EXTRAS = ("G111111", "G111100", "G111110", "G000000", "G101110")
GROUPS = [("LB", *CORE[10:]), CORE[5:10], CORE[:5], EXTRAS]
TAGS = sum(GROUPS, ())
assert len(set(TAGS)) == len(TAGS) == 22


def decode(tag):
    if tag == "LB":
        return ((0.15, 0.0075, 2), (0.05, 0.0025, 2))
    a, b, c, d, e, f = map(int, tag[1:])
    return (
        ((0.12, 0.18)[a], (0.0035, 0.0075)[c], 2 + e),
        ((0.02, 0.05)[b], (0.001, 0.0025)[d], 1 + f),
    )


PARAMS = {t: decode(t) for t in TAGS}
assert PARAMS["G111101"] == ((0.18, 0.0075, 2), (0.05, 0.0025, 2))


def data():
    a = args()
    prior = a.run.parent / "010"
    assert sha(prior / "SHA256SUMS") == PIN
    assert sha(a.run / "plan.md") == sha(CODE / "experiments/grid_plan.md") == PLAN
    assert "Verified all" in (a.run / "datasets.log").read_text()
    hashes = {l[66:]: l[:64] for l in (prior / "SHA256SUMS").read_text().splitlines()}
    for name in (
        "common.py",
        "exposure.py",
        "metrics.py",
        "front_replay.py",
        "front_audit.py",
        "front_stats.py",
    ):
        assert sha(CODE / "experiments" / name) == hashes["code/experiments/" + name]
    for name in (
        "inputs.json",
        "selections.csv",
        "add_fills.csv",
        "LB/daily.csv.gz",
        "LB/actions.csv.gz",
        "LB/orders.csv.gz",
        "LB/layers.csv.gz",
        "LB/expired.json",
        "summary.csv",
    ):
        assert sha(prior / name) == hashes[name]
    assert sha(a.ref / "selections.csv") == hashes["selections.csv"]
    old = json.loads((prior / "inputs.json").read_text())
    for k, v in old["inputs"].items():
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
