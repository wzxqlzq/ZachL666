"""Descriptive slot check after observing the original 8/10/12 sensitivity."""

import sys
from pathlib import Path
import numpy as np
from .common import write, read, dump, seal
from .transfer_replay import RANKJOB, Experiment, BOOKS, POOLS, MODES
from .transfer_stats import block, value
from .panel import presence

PIN = "00d6a2e1a5931376b352e0dd3cf2cc548771128fc71d49b8463a4f85c9cb8b74"


def run(root, storage, data):
    e = Experiment(root, storage, data)
    assert seal(storage / "053") == PIN
    rows = read(storage / RANKJOB / "choices.csv")
    live = presence(data, "CN", e.v.days)
    for a in POOLS:
        weekly = {
            x["week"]: x["selected"].split(",")
            for x in rows
            if x["universe"] == a + "_n12"
        }
        for n in range(8, 13):
            tag = "ref" if n == 10 else "n" + str(n)
            active = frozenset()
            days = []
            for d, u in zip(e.v.days, live, strict=True):
                if d in weekly:
                    active = frozenset(weekly[d][:n])
                if a == "CSI":
                    active &= u
                days.append(active)
            label = a + "_" + tag
            if n in [8, 10, 12]:
                assert e.pools[label] == days
            else:
                e.pools[label] = days
    for k in BOOKS:
        for n in [9, 11]:
            tag = "n" + str(n)
            e.spec[k + "_" + tag] = dict(
                e.spec[k], ranking=tag, variant=tag, group="additional"
            )
    dump(
        root / "additional.json",
        {k: x for k, x in e.spec.items() if x["group"] == "additional"},
    )
    summary = []
    for k in BOOKS:
        for n in range(8, 13):
            key = k if n == 10 else k + "_n" + str(n)
            for a in POOLS:
                for m in MODES:
                    t = f"base_0_{a}_{key}_{m}"
                    if n in (9, 11):
                        e.replay(key, a, m)
                        path = e.curves[t]
                    else:
                        with np.load(storage / "053/curves.npz") as z:
                            path = z[t]
                    for p, y in [("full", 2017), ("late", 2022), ("recent", 2025)]:
                        s = value(path, block(e.days, y)[0])
                        summary.append(
                            dict(strategy=k, pool=a, case=m, slots=n, period=p, **s)
                        )
            print("verified", k, n)
    e.finish()
    write(root / "details.csv", summary)
    out = []
    for k in BOOKS:
        for a in POOLS:
            for p in ["full", "late", "recent"]:
                for n in range(8, 13):
                    r1, r2 = [
                        x
                        for x in summary
                        if (x["strategy"], x["pool"], x["period"], x["slots"])
                        == (k, a, p, n)
                    ]
                    assert r1["case"] == "auction" and r2["case"] == "guard02"
                    out.append(
                        dict(
                            strategy=k,
                            pool=a,
                            period=p,
                            slots=n,
                            auction=r1["sharpe"],
                            guard02=r2["sharpe"],
                            score=min(r1["sharpe"], r2["sharpe"]),
                            dd=max(r1["mdd"], r2["mdd"]),
                        )
                    )
                print(
                    k,
                    a,
                    p,
                    [(round(z["score"], 3), round(z["dd"], 3)) for z in out[-5:]],
                )
    write(root / "scores.csv", out)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
