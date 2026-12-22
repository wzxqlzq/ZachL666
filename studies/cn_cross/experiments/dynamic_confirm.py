"""Complete only the existing stress suite for the post hoc local high score."""

import lzma
import sys
from copy import copy
from pathlib import Path
import numpy as np
from studies.cn_cross.experiments.dynamic import prepare, trial, REFS
from studies.cn_cross.experiments.dynamic_near import (
    P,
    PARENT,
    seal,
    neighborhood,
    Tickets,
)
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.manage import digest
from vnpy_research.reporting import write_json

Q = ROOT / "031"
PIN31 = "a6478a3da5be2ace20e7c71dab7fae22c89a84f85b5f1fe765f71ce0af0f02a2"


def run(root, data):
    assert seal(P)[0] == PARENT
    sig, files = seal(Q)
    assert sig == PIN31
    for n, h in files.items():
        if n.startswith("source/"):
            assert digest(CODE / n[7:]) == h
    write_json(root / "parent.json", dict(run=Q.name, sha=sig, files=files))
    near = [x for x in read(Q / "near.csv") if x["scenario"] == "normal"]
    best = max(
        (x for x in near if int(x["eligible"])), key=lambda x: float(x["sharpe"])
    )["strategy"]
    assert best == "S30_C26_A10"
    design = {
        k: p
        for k, p in neighborhood().items()
        if k == best or p["cap"] == 0 or (p["cap"] == 25 and p["limit"] in (0, 10))
    }
    assert len(design) == 10
    with exclusive():
        env = prepare(root, data, design)
    h, v, calendar, old = env
    alt = copy(v)
    alt.pools = dict(v.pools)
    alt.pools[REFS["B"]] = v.pools[REFS["F"]]
    alternative = (h, alt, calendar, old)
    rows = []
    checks = []
    navs = {}
    matched = 0
    with (
        np.load(P / "nav.npz") as nv,
        np.load(Q / "nav.npz") as local,
        lzma.open(root / "fills.csv.xz", "xt", preset=2, newline="") as f,
    ):
        tape = Tickets(f, v.ix)
        for key, meta in design.items():
            specific = next(x["top3"].split("|") for x in near if x["strategy"] == key)
            for scene in ("normal", "double", "drop3", "common", "pool", "tw8"):
                remove = {
                    "drop3": specific,
                    "common": ["600938.SSE", "600025.SSE", "601669.SSE"],
                }.get(scene, ())
                tape.reset()
                row, check, _, nav, _, _ = trial(
                    alternative if scene == "tw8" else env,
                    key,
                    meta,
                    scene,
                    remove,
                    tape,
                )
                token = scene + "_" + key
                if token in nv:
                    assert np.array_equal(nv[token], nav)
                    matched += 1
                elif token in local:
                    assert np.array_equal(local[token], nav)
                    matched += 1
                else:
                    assert key == best and scene != "normal"
                navs[token] = nav
                rows.append(
                    dict(
                        **row,
                        early=len(tape.soon),
                        cap_events=len(tape.caps),
                        budget_events=len(tape.budgets),
                    )
                )
                checks.append(check)
            print(key, len(rows), matched, flush=True)
    assert matched == 55 and len(navs) == 60
    write(root / "repeat.csv", rows)
    write(root / "audit.csv", checks)
    with (root / "nav.npz").open("xb") as out:
        np.savez_compressed(out, **navs)
    print("matched", matched, "max error", max(x["max_error"] for x in checks))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
