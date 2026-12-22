"""Audit chronological candidate-count effects and earlier-period dependence."""

from pathlib import Path
import sys
import numpy as np
from .common import guard, seal, load, write, read, dump
from .transfer_stats import value, paired
from .transfer_replay import BOOKS, MAIN, POOLS, MODES

PINS = {
    "053": "00d6a2e1a5931376b352e0dd3cf2cc548771128fc71d49b8463a4f85c9cb8b74",
    "057": "c321651f5a00d99699e2ecdfd7e517fdcebbf7395b343dabc7ab5147d7c8d27b",
    "058": "446b974c9620a8866e9500e48ee8bba1b2dafd5ac1c401026dada8366bc4af23",
    "059": "f2d7008a017f517a05c88f1ba3014b8bb48979ffc7c8417b4a409cd488635fa3",
    "060": "5be2c7564b7c02257cdd9824ea771311de5d507e65fb29937b450a8c0de6a91d",
}


def diagnose(root, storage):
    guard(root)
    curves = {}
    for j, h in PINS.items():
        assert seal(storage / j) == h
    for job in ["053", "060"]:
        with np.load(storage / job / "curves.npz") as z:
            curves.update(dict(z))
    days = load(storage / "053/sessions.json")
    yr = np.array([int(x[:4]) for x in days])
    spans = {
        "full": yr >= 2017,
        "early": yr < 2022,
        "late": yr >= 2022,
        "recent": yr >= 2025,
        **{"drop" + str(y): yr != y for y in sorted(set(yr))},
    }
    out = []
    checks = []
    observed = read(storage / "060/scores.csv")
    for k in BOOKS:
        for name, take in spans.items():
            store = {}
            for a in POOLS:
                fields = {}
                for n in range(8, 13):
                    tag = k if n == 10 else k + "_n" + str(n)
                    stats = []
                    for m in MODES:
                        x = curves[f"base_0_{a}_{tag}_{m}"]
                        gross = x[1:] / x[:-1]
                        z = np.r_[1.0, np.cumprod(gross[take])]
                        store.setdefault(tag, {})[a, m] = z
                        stats.append(value(z))
                    score = min(v["sharpe"] for v in stats)
                    dd = max(v["mdd"] for v in stats)
                    fields[f"n{n}"] = score
                    fields[f"d{n}"] = dd
                    if name in ["full", "late", "recent"]:
                        (prior,) = [
                            x
                            for x in observed
                            if x["strategy"] == k
                            and x["period"] == name
                            and int(x["slots"]) == n
                            and x["pool"] == a
                        ]
                        assert abs(score - float(prior["score"])) < 1e-10
                out.append(
                    dict(
                        strategy=k,
                        pool=a,
                        span=name,
                        **fields,
                        delta=fields["n10"] - fields["n8"],
                        peak=fields["n10"] - (fields["n9"] + fields["n11"]) / 2,
                    )
                )
                if k == MAIN:
                    print(
                        a,
                        name,
                        *[round(fields[f"n{n}"], 3) for n in range(8, 13)],
                        round(out[-1]["delta"], 3),
                    )
            if k == MAIN and name in ["full", "early", "late", "recent"]:
                for r in paired(store, controls=[MAIN + "_n8"]):
                    checks.append(dict(period=name, **r))
                    print(
                        "paired",
                        name,
                        r["case"],
                        *[
                            round(r[t], 3)
                            for t in [
                                "CSI",
                                "CSI_lo",
                                "CSI_hi",
                                "F300",
                                "F300_lo",
                                "F300_hi",
                            ]
                        ],
                    )
    write(root / "omissions.csv", out)
    write(root / "intervals.csv", checks)
    comparison = read(storage / "059/terminal_test.csv")
    diff = []
    for r in comparison:
        if r["scenario"] != "base":
            continue
        (alt,) = [
            x
            for x in comparison
            if x["scenario"] == "last"
            and all(x[k] == r[k] for k in ["strategy", "pool", "case"])
        ]
        diff.append(abs(float(alt["sharpe"]) - float(r["sharpe"])))
    folds = read(storage / "057/one_year.csv")
    with np.load(storage / "057/curves.npz") as cold:
        for r in folds:
            if r["account"] != "cold":
                continue
            nav = cold[f"base_{r['year']}_{r['pool']}_{r['key']}_{r['case']}"]
            start, end = days.index(r["start"]), days.index(r["end"])
            assert np.all(nav[: start + 1] == 1e7)
            x = value(nav, start, end + 1)
            for col in ["sharpe", "cagr", "mdd"]:
                assert abs(x[col] - float(r[col])) < 1e-10
    audit = dict(
        checked=len(observed),
        terminal_max_change=max(diff),
        cold_checks=sum(t["account"] == "cold" for t in folds),
    )
    print(audit)
    dump(root / "audit.json", audit)


if __name__ == "__main__":
    diagnose(*map(Path, sys.argv[1:]))
