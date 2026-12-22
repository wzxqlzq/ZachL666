"""Fixed rolling protocol. No forward account information enters fit()."""

import gc
import sys
import time
from pathlib import Path
from multiprocessing import get_context
import numpy as np
from .base import ROOT, REF, guard, check, load, dump, write, digest
from .market import init
from .run import one, ENV, CASES, perf
from .lock import CURRENT, pair, pick

ALIASES = dict(A=CURRENT, B="step_n8_NT12", C="split_ref_10_N001")
YEARS = range(2016, 2027)
END = "2026-09-24"
PIN = "1191e9ef087715e468bf3c05a71ebd676e54aea1a1794319f2c4a41b74f7b9c8"


def catalog(prior):
    assert digest(prior / "pins.json") == PIN
    hashes = load(prior / "pins.json")
    defs = {}
    for x in ("012", "021"):
        defs.update(load(check(ROOT / x, hashes[x]) / "jobs.json"))
    jobs = {}
    for k, source in ALIASES.items():
        d = defs[source]
        p = d.get("policy")
        if not p:
            p = dict(
                d["steps"],
                mode="F",
                gap=None,
                ceiling=0.0,
                budget=0.0,
                active=False,
                priority="code",
            )
        assert len(p["risks"]) == len(p["caps"]) == 1 and not p["legacy"]
        cap, risk, stop, trail = p["caps"][0], p["risks"][0], p["stops"][0], p["trail"]
        base = dict(pool=d["pool"], policy=dict(p, stops=[2.0]), stop=float(stop))
        jobs[k] = base
        for sign, label in [(-1, "lo"), (1, "hi")]:
            for name, param, value in [
                ("risk", "risks", [round(risk * (1 + sign * 0.2), 7)]),
                ("cap", "caps", [round(cap + sign * 0.02, 5)]),
                ("trail", "trail", round(trail + sign * 0.01, 4)),
                ("stop", None, stop + sign * 0.25),
            ]:
                jobs[k + "_" + name + "_" + label] = (
                    dict(base, policy={**base["policy"], param: value})
                    if param
                    else dict(base, stop=value)
                )
    assert len(jobs) == 27 and all(d["policy"]["initial"] == 1e7 for d in jobs.values())
    return jobs


def calendar(early):
    days = (
        load(early / "info.json")["days"]
        + load(REF / "ledger/inputs.json")["days"][120:]
    )
    days = days[: days.index(END) + 1]
    assert days[-1] == END and days == sorted(set(days))
    return days


def limits(days, start, stop):
    seq = [d for d in days if start <= int(d[:4]) <= stop]
    return seq[0], seq[-1]


def choose(score):
    families = {}
    for f in ALIASES:
        keys = [k for k in score if k[0] == f]
        assert len(keys) == 9
        families[f] = dict(
            worst=score[f]["worst"],
            growth=score[f]["growth"],
            score=float(np.median([score[k]["score"] for k in keys])),
            passed=sum(score[k]["worst"] <= 0.30 for k in keys),
        )
    return dict(
        center=pick(score, list(ALIASES))[0],
        local=pick(score, list(score))[0],
        median=pick(families, [k for k in families if families[k]["passed"] >= 5])[0],
    ), families


def compute(args):
    year, data, early, extra, days, jobs = args
    start, end = limits(days, year - 5, year - 1)
    assert end < str(year)
    m = init(data, early, extra, start, end)
    ENV.update(m=m, jobs=jobs)
    summary = {}
    metrics = []
    for k in jobs:
        key, both = one(k)
        assert key == k
        sub = []
        for mode in CASES:
            nav, details = both[mode]
            s = perf(nav)
            sub.append(s)
            metrics.append(
                dict(year=year, start=start, end=end, k=k, mode=mode, **s, **details)
            )
        summary[k] = pair(sub)
    ENV.clear()
    chosen, families = choose(summary)
    return (
        year,
        metrics,
        dict(first=start, last=end, chosen=chosen, groups=families, scores=summary),
    )


def fit(root, ref, data, early, extra, prior):
    guard(root, ref)
    jobs = catalog(prior)
    dump(root / "grid.json", jobs)
    days = calendar(early)
    t = time.monotonic()
    locked = {}
    scores = []
    gc.collect()
    gc.freeze()
    with get_context("fork").Pool(2, maxtasksperchild=1) as pool:
        for y, metrics, plan in pool.imap(
            compute, [(y, data, early, extra, days, jobs) for y in YEARS]
        ):
            assert len(metrics) == 54
            print(
                y,
                plan["chosen"],
                max(x["max_error"] for x in metrics),
                round(time.monotonic() - t, 1),
            )
            dump(root / f"train_{y}.json", plan)
            write(root / f"scores_{y}.csv", metrics)
            locked[str(y)] = plan
            scores += metrics
    dump(root / "locked.json", locked)
    write(root / "training.csv", scores)
    print("locked", len(locked), len(scores))


if __name__ == "__main__":
    fit(*map(Path, sys.argv[1:]))
