"""Local perturbations and common exclusions, without reopening the ranking."""

from pathlib import Path
from copy import copy
import csv
import lzma
import sys
import numpy as np
from studies.cn_cross.experiments.dynamic import BOOKS, REFS, prepare, trial, null
from studies.cn_cross.experiments.drawdown import write, read
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.funding import exclusive
from studies.manage import digest
from vnpy_research.reporting import write_json

PARENT = "30f69e43bc0c1572f8da595d1e2df581a1029ab445bc163722f7c9e990c22920"
P = ROOT / "030"


def neighborhood():
    d = {null(k): dict(base=k, cap=0, kind="N", limit=0) for k in BOOKS}
    for k in BOOKS:
        for c in (24, 25, 26):
            for m, r in (("N", 0), ("A", 9), ("A", 10), ("A", 11)):
                d[f"{k}_C{c}_{m}{r:02}"] = dict(base=k, cap=c, kind=m, limit=r)
    return d


class Tickets:
    def __init__(self, file, index):
        self.w = csv.writer(file)
        self.idx = index
        self.w.writerow(
            "scenario strategy day symbol entry signal side layer qty price reason".split()
        )

    def reset(self):
        self.soon = set()
        self.early = 0.0
        self.caps = set()
        self.budgets = set()
        self.buys = 0.0

    def writerow(self, x):
        self.w.writerow(x)
        _, _, d, s, entry, signal, side, layer, q, price, reason = x
        if side == "BUY":
            self.buys += price * q
        elif reason in ("cap", "budget"):
            (self.caps if reason == "cap" else self.budgets).add((d, s))
            if self.idx[d] - self.idx[entry] == 1:
                assert signal == entry
                self.soon.add((d, s))
                self.early += q * price


def run(root, data):
    sig, files = seal(P)
    assert sig == PARENT
    for n, h in files.items():
        if n.startswith("source/"):
            assert digest(CODE / n[7:]) == h
    write_json(root / "parent.json", dict(run=P.name, sha=sig, files=files))
    design = neighborhood()
    with exclusive():
        env = prepare(root, data, design)
    h, v, calendar, old = env
    alt = copy(v)
    alt.pools = dict(v.pools)
    alt.pools[REFS["B"]] = v.pools[REFS["F"]]
    alternate = (h, alt, calendar, old)
    prior = read(P / "normal.csv")
    keys = set(x["strategy"] for x in prior)
    common = [key for key in design if key in keys]
    assert len(common) == 9 and len(design) == 39
    drop = max(prior, key=lambda x: float(x["sharpe"]))["top3"].split("|")
    assert drop == ["600938.SSE", "600025.SSE", "601669.SSE"]
    checks = []
    rows = []
    navs = {}
    with (
        np.load(P / "nav.npz") as nv,
        lzma.open(root / "fills.csv.xz", "xt", preset=2, newline="") as f,
    ):
        tape = Tickets(f, v.ix)
        for scene, seq, environment, remove in [
            ("normal", list(design), env, ()),
            ("common", common, env, drop),
            ("tw8", common, alternate, ()),
        ]:
            for key in seq:
                tape.reset()
                row, check, _, nav, _, _ = trial(
                    environment, key, design[key], scene, remove, tape
                )
                if scene == "normal" and key in keys:
                    assert np.array_equal(nav, nv["normal_" + key])
                checks.append(check)
                navs[scene + "_" + key] = nav
                rows.append(
                    dict(
                        **row,
                        early=len(tape.soon),
                        early_amount=tape.early,
                        cap_events=len(tape.caps),
                        budget_events=len(tape.budgets),
                        both_events=len(tape.budgets & tape.caps),
                        bought=tape.buys,
                    )
                )
            print(scene, len(rows), flush=True)
    assert len(navs) == 57
    write(root / "near.csv", rows)
    write(root / "audit.csv", checks)
    with (root / "nav.npz").open("xb") as out:
        np.savez_compressed(out, **navs)
    print("matched", len(common), "max error", max(w["max_error"] for w in checks))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
