"""Annual hold-forward switch check. Restart the two chosen winners and fixed controls."""

import sys
from pathlib import Path
import numpy as np
from .common import write
from .transfer_stats import collect, panel, select, YEARS, block, value
from .transfer_replay import MODES, POOLS, Experiment, BOOKS, MAIN

GRID_RUNS = {
    "052": "eac27e55dc1f0502f0f940f4e56874efeb7691efb0226e7871f1a3efcef78e64",
    "053": "00d6a2e1a5931376b352e0dd3cf2cc548771128fc71d49b8463a4f85c9cb8b74",
}


def walk(root, storage, data):
    e = Experiment(root, storage, data)
    days, spec, c, _ = collect(storage, GRID_RUNS)
    assert e.days == days and spec == e.spec
    carry = panel(c)
    grid = {k: x for k, x in carry.items() if spec[k]["group"] == "grid"}
    assert len(grid) == 120
    winners = select(grid, days)
    print("plans", [(r["year"], r["pool"], r["key"]) for r in winners])
    write(root / "winners.csv", winners)
    for year in [2019, *YEARS]:
        tests = sorted(
            set(BOOKS)
            | {MAIN + "_n8", MAIN + "_n12"}
            | {r["key"] for r in winners if r["year"] == year}
        )
        for k in tests:
            for a in POOLS:
                for m in MODES:
                    e.replay(k, a, m, year)
                    if k == MAIN and year == 2019:
                        with np.load(storage / "036/nav.npz") as z:
                            assert np.array_equal(
                                z["base__" + a + "__" + m],
                                e.curves[f"base_2019_{a}_{k}_{m}"],
                            )
        print("restarted", year, len(tests))
    e.finish()
    tests = []
    groups = {}
    for year in YEARS:
        start, end = block(days, year, year + 1)
        models = {
            "fixed": MAIN,
            "22N": BOOKS[1],
            "24A": BOOKS[2],
            "slots8": MAIN + "_n8",
            "slots12": MAIN + "_n12",
        }
        for r in winners:
            if r["year"] == year:
                models["from_" + r["pool"]] = r["key"]
        for mode in ["cold", "carry"]:
            for a in POOLS:
                for method, k in models.items():
                    for m in MODES:
                        nav = (
                            e.curves[f"base_{year}_{a}_{k}_{m}"]
                            if mode == "cold"
                            else carry[k][a, m]
                        )
                        metrics = value(nav, start, end)
                        group = (mode, a, method, m)
                        tests.append(
                            dict(
                                year=year,
                                start=days[start],
                                end=days[end - 1],
                                account=mode,
                                pool=a,
                                method=method,
                                key=k,
                                case=m,
                                **metrics,
                            )
                        )
                        groups.setdefault(group, []).append(
                            nav[start + 1 : end + 1] / nav[start:end]
                        )
    write(root / "one_year.csv", tests)
    joined = []
    for (mode, a, method, m), gross in groups.items():
        for span, count in [("thru2025", 5), ("all", 6)]:
            x = np.r_[1.0, np.cumprod(np.concatenate(gross[:count]))]
            score = value(x)
            rows = [
                r
                for r in tests
                if (r["account"], r["pool"], r["method"], r["case"])
                == (mode, a, method, m)
            ]
            base = [
                r
                for r in tests
                if (r["account"], r["pool"], r["method"], r["case"])
                == (mode, a, "fixed", m)
            ]
            assert [r["year"] for r in rows] == [r["year"] for r in base] == list(YEARS)
            wins = sum(
                u["sharpe"] > v["sharpe"] + 1e-10
                for u, v in zip(rows[:count], base[:count], strict=True)
            )
            tied = sum(
                abs(u["sharpe"] - v["sharpe"]) <= 1e-10
                for u, v in zip(rows[:count], base[:count], strict=True)
            )
            joined.append(
                dict(
                    account=mode,
                    pool=a,
                    method=method,
                    case=m,
                    period=span,
                    wins=wins,
                    tied=tied,
                    loss=count - wins - tied,
                    **score,
                )
            )
            print(
                "joined",
                span,
                mode,
                a,
                method,
                m,
                round(score["sharpe"], 3),
                round(score["mdd"], 4),
                wins,
                tied,
            )
    write(root / "joined.csv", joined)
    cold = []
    for y in [2019, *YEARS]:
        i = block(days, y)[0]
        for k in [*BOOKS, MAIN + "_n8", MAIN + "_n12"]:
            for a in POOLS:
                for m in MODES:
                    nav = e.curves[f"base_{y}_{a}_{k}_{m}"]
                    cold.append(
                        dict(start=days[i], strategy=k, pool=a, case=m, **value(nav, i))
                    )
    write(root / "starts.csv", cold)
    print("2019 matched, annual blocks", len(tests), len(joined))


if __name__ == "__main__":
    walk(*map(Path, sys.argv[1:]))
