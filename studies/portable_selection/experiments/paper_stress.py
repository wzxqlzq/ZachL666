"""Single pre-registered candidate. No search or parameter selection."""

from pathlib import Path
import sys
from bisect import bisect_left
from unittest.mock import patch
from dataclasses import replace
import numpy as np
from .common import seal, write, read, dump
from .cn_analysis import metrics, MODES
from .transfer_replay import Experiment, POOLS

PIN = {
    "053": "00d6a2e1a5931376b352e0dd3cf2cc548771128fc71d49b8463a4f85c9cb8b74",
    "062": "d31ba1c1fe319dfc1e52f533a41569afc8c210085d7cee2e978539a2057bf67c",
}
KEY = "30A-26-VH_n8"


def assess(nav, days, start):
    i = bisect_left(days, str(start)) if start else 0
    r = metrics(nav[i:])
    for k in ("peak", "valley"):
        j = i + r[k]
        r[k] = days[j - 1] if j else "INITIAL"
    return dict(first=days[i], last=days[-1], **r)


def run(root, storage, data):
    e = Experiment(root, storage, data)
    assert all(seal(storage / k) == h for k, h in PIN.items())
    checks = {x["tag"]: x["order_sha"] for x in read(storage / "053/accounts.csv")}
    execute = e.p.executions
    rows = []
    with np.load(storage / "053/curves.npz") as z:
        for scenario, year, slip, share in [
            ("base", 0, 0.0005, 0),
            ("slip10", 0, 0.001, 0),
            ("cap01_slip10", 0, 0.001, 0.01),
            *[("base", y, 0.0005, 0) for y in range(2018, 2026)],
        ]:
            e.events[scenario] = e.events["base"]
            e.markets[scenario] = e.markets["base"]

            def executions(market, slip=slip, share=share):
                return {
                    m: replace(v, slip=slip, share=share)
                    for m, v in execute(market).items()
                }

            with patch.object(e.p, "executions", executions):
                for a in POOLS:
                    for m in MODES:
                        e.replay(KEY, a, m, year=year, scenario=scenario)
                        x = e.rows[-1]
                        k = x["tag"]
                        nav = e.curves[k]
                        if not year and scenario == "base":
                            assert (
                                np.array_equal(nav, z[k])
                                and checks[k] == x["order_sha"]
                            )
                        for start in (
                            [0, 2022, 2025]
                            if not year and scenario == "base"
                            else [year]
                        ):
                            q = assess(nav, e.days, start)
                            criterion = "diagnostic"
                            if not year and (
                                scenario == "slip10"
                                or scenario == "base"
                                and start != 2025
                            ):
                                good = (
                                    q["sharpe"] > 0
                                    if start or scenario == "base"
                                    else q["total"] > 0
                                )
                                criterion = (
                                    "pass"
                                    if good and (start or q["mdd"] <= 0.30)
                                    else "fail"
                                )
                            rows.append(
                                dict(
                                    pool=a,
                                    mode=m,
                                    execution=scenario,
                                    year=year,
                                    slice=start,
                                    gate=criterion,
                                    **q,
                                    **{
                                        name: (x[name] if start == year else "")
                                        for name in [
                                            "buys",
                                            "sells",
                                            "partial",
                                            "above_bid",
                                            "up_limit",
                                            "down_limit",
                                            "no_quote",
                                            "capacity",
                                            "max_error",
                                        ]
                                    },
                                )
                            )
            print(scenario, year, len(rows))
    e.finish()
    write(root / "review.csv", rows)
    tests = [x for x in rows if x["gate"] != "diagnostic"]
    assert len(tests) == 12 and len(rows) == 52
    dump(
        root / "gate.json",
        dict(
            ok=all(x["gate"] == "pass" for x in tests),
            n=len(tests),
            frozen=KEY,
            pins=PIN,
            plan=seal(root / "source"),
        ),
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
