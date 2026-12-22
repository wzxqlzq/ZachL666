"""Additional families from the previously archived split and pursuit studies."""

from itertools import product
from .lock import combine, pick, summarize
from .base import guard, write, dump
import sys
from pathlib import Path


def designs():
    from cnfreeze.strategies.pursuit import policy, PLANS
    from cnfreeze.strategies.split import G, SINGLE

    jobs = {}

    def step(family, pool, key, p):
        jobs[family + "_" + key] = dict(
            pool="CSI_" + pool, steps=p, stop=p["stops"][0], family=family
        )

    for pool in ("ref", "D", "F"):
        for trail in (0.0, 0.1):
            f = f"split_{pool}_{int(trail * 100):02}"
            for key, inp in {**G, **SINGLE}.items():
                step(f, pool, key, dict(policy(trail=trail), **inp))
        for key, x in PLANS.items():
            if key.startswith(("J", "K", "F10T", "U10T")) or key in ("F10", "U10"):
                step("pursuit_" + pool, pool, key, x)
        for risk in (100, 75, 50, 30, 25):
            step(
                "low_" + pool,
                pool,
                "R" + str(risk),
                policy(0, risk / 10000, trail=0, legacy=True),
            )
    for scenario, n, kind in product(
        ("room", "wide"), (1, 2), ("plain", "raw", "both", "lock", "layer")
    ):
        jobs[f"profit_{scenario}_{n}_{kind}"] = dict(
            pool="CSI_n8",
            size=scenario,
            initial=n,
            kind=kind,
            family="profit_" + scenario,
        )
    return jobs


def lock(root, ref, train):
    guard(root, ref)
    days, data, jobs, pins = combine([train])
    assert days[0] == "2010-11-08" and days[-1] == "2019-12-31"
    assert len(jobs) == 548
    scores, t = summarize(data)
    write(root / "scores.csv", scores)
    dump(root / "jobs.json", jobs)
    dump(root / "pins.json", pins)
    rows = []
    for group in sorted({v["family"] for v in jobs.values()}):
        keys = [s for s, v in jobs.items() if v["family"] == group]
        best, n = pick(t, keys)
        suffix = {
            "split": "N110",
            "low": "R100",
            "pursuit": "F10",
            "profit": "2_plain",
        }[group.split("_")[0]]
        b = group + "_" + suffix
        assert b in keys
        rows.append(
            dict(group=group, count=len(keys), passed=n, winner=best, baseline=b)
        )
    write(root / "locked.csv", rows)
    print("locked", len(rows), len(jobs), sum(r["passed"] for r in rows))


if __name__ == "__main__":
    lock(*map(Path, sys.argv[1:]))
