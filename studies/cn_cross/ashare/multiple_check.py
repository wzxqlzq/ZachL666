"""Post-screen multiplicity check and expanding annual splits, on frozen paths only."""

import json
import sys
import shutil
from pathlib import Path
import numpy as np
from studies.manage import verify
from studies.cn_cross.validation.metrics import DRAWS, SEED, sharpe, performance
from studies.cn_cross.validation.pyramid_stats import resample
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.pursuit_check import seal
from .paired import ROOT, KEYS, MECHANISMS, write_json
from .metric_challenge import HASH, SRC


def describe(r):
    lev = np.r_[1.0, np.cumprod(1 + r)]
    d = performance(lev, r)
    d.update(
        sortino=r.mean() * 252 / np.sqrt(np.mean(np.minimum(r, 0) ** 2) * 252),
        mar=d["annual"] / -d["drawdown"],
    )
    return d


def run(root, source):
    assert (
        __debug__
        and root.resolve().parent == ROOT.resolve()
        and source.resolve() == (ROOT / SRC).resolve()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert seal(source)[0] == HASH
    shutil.copyfile(__file__, root / Path(__file__).name)
    days = json.loads((source / "days.json").read_bytes())
    original = read(source / "retested.csv")
    keys = list(dict.fromkeys(x["strategy"] for x in original))
    assert len(keys) == 305
    series = {}
    with np.load(source / "retested.npz") as nv:
        for x in original:
            k, m = x["strategy"], x["case"]
            nav = np.r_[INITIAL, nv[k + "__" + m]]
            series[k, m] = np.diff(nav) / nav[:-1]
            assert abs(sharpe(series[k, m]) - float(x["sharpe"])) < 1e-10
    # Synchronous circular draws. Maximum over both mechanisms and ALL
    # parameters, including those failing the observed drawdown constraint.
    rows = []
    maximum = np.zeros(DRAWS)
    for m in MECHANISMS:
        base = series[KEYS[0], m]
        sb = sharpe(base)
        baseline = resample(base[:, None], 60)[0]
        for k in keys:
            if k == KEYS[0]:
                continue
            r = series[k, m]
            point = sharpe(r) - sb
            simulated = resample(r[:, None], 60)[0] - baseline
            maximum = np.maximum(maximum, np.abs(simulated - point))
            lo, hi = np.quantile(simulated, [0.025, 0.975])
            rows.append(dict(strategy=k, case=m, delta=point, low=lo, high=hi))
    q = np.quantile(maximum, 0.95)
    for row in rows:
        delta = row["delta"]
        row.update(
            sim_low=delta - q,
            sim_high=delta + q,
            adjusted_p=(1 + sum(maximum >= abs(delta))) / (DRAWS + 1),
        )
    write(root / "adjusted.csv", rows)
    years = []
    choices = []
    for y in range(2022, 2027):
        a = next(i for i, d in enumerate(days) if d[:4] == str(y))
        b = next((i for i, d in enumerate(days) if d[:4] > str(y)), len(days))
        train = {}
        test = {}
        for k in keys:
            for m in MECHANISMS:
                r = series[k, m]
                train[k, m] = describe(r[:a])
                obs = test[k, m] = describe(r[a:b])
                years.append(dict(strategy=k, case=m, year=y, **obs))
        eligible = [
            k for k in keys if all(train[k, m]["drawdown"] >= -0.3 for m in MECHANISMS)
        ]
        for metric in ("sharpe", "sortino", "mar"):

            def worst(k, metric=metric, train=train):
                return min(train[k, m][metric] for m in MECHANISMS)

            winning = sorted(eligible, key=lambda k: (-worst(k), k))[0]
            for m in MECHANISMS:
                x = test[winning, m]
                choices.append(
                    dict(
                        year=y,
                        case=m,
                        metric=metric,
                        strategy=winning,
                        score=worst(winning),
                        start=days[a],
                        end_day=days[b - 1],
                        annual=x["annual"],
                        total=x["total"],
                        sharpe=x["sharpe"],
                        drawdown=x["drawdown"],
                        reference=test[KEYS[0], m]["sharpe"],
                    )
                )
    write(root / "years.csv", years)
    write(root / "walk.csv", choices)
    write_json(
        root / "review.json",
        dict(
            source=HASH,
            comparisons=len(rows),
            radius=q,
            seed=SEED,
            block=60,
            draws=DRAWS,
            argv=sys.argv,
        ),
    )
    print("joint", len(rows), q, "years", len(years), len(choices))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
