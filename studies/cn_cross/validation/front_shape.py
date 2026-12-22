"""Separate the first-layer budget from the maximum number of purchases.

All policies allocate the remaining capital and risk equally among subsequent
layers. Shared trading-day bootstrap draws preserve the paired dependence of
all four legs of each two-order Sharpe decomposition.
"""

from collections import defaultdict
import json
from pathlib import Path
import sys

import numpy as np

from studies.cn_cross.experiments.drawdown import INITIAL, ROOT, read, write
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.validation.front_stats import get, record, summarize_trades
from studies.cn_cross.validation.metrics import DRAWS, SEED
from studies.cn_cross.validation.pyramid_stats import PERIODS, resample
from studies.manage import digest, verify


CASES = "ABCDEF"
FIRST = ("05", "10", "12", "15", "18")
MODES = [s + n + f for s in "UL" for n in "24" for f in FIRST]
BLOCK = 60
LIMIT = 0.30


def comparisons():
    for stop in "UL":
        for n in "24":
            for first in FIRST:
                for ref in ("05", "15"):
                    if first != ref:
                        yield stop + n + first, stop + n + ref
        for first in FIRST:
            yield stop + "2" + first, stop + "4" + first
    for n in "24":
        for first in FIRST:
            yield "L" + n + first, "U" + n + first
    yield "L215", "L405"


def components(scores):
    """Apply the same linear contrasts to observed and resampled Sharpes."""
    first2 = scores["L215"] - scores["L205"]
    first4 = scores["L415"] - scores["L405"]
    layers05 = scores["L205"] - scores["L405"]
    layers15 = scores["L215"] - scores["L415"]
    total = scores["L215"] - scores["L405"]
    first = (first2 + first4) / 2
    layers = (layers05 + layers15) / 2
    interaction = first2 - first4
    for value in (first2 + layers05, first4 + layers15, first + layers):
        np.testing.assert_allclose(value, total, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(interaction, layers15 - layers05, rtol=1e-12, atol=1e-12)
    return dict(
        total=total,
        first=first,
        layers=layers,
        first2=first2,
        first4=first4,
        layers05=layers05,
        layers15=layers15,
        interaction=interaction,
    )


def analyze(case, period, start, by, matrices, tables, pairs):
    series = np.column_stack([matrices[case, m][start:] for m in MODES])
    with exclusive():
        draws = resample(series, BLOCK)
    assert draws.shape == (len(MODES), DRAWS) and np.isfinite(draws).all()
    samples = dict(zip(MODES, draws, strict=True))
    observed = {m: by[case, m, period] for m in MODES}
    fields = "annual sharpe drawdown effective usage rate".split()
    for trial, base in pairs:
        delta = {f: observed[trial][f] - observed[base][f] for f in fields}
        low, high = np.quantile(samples[trial] - samples[base], [0.025, 0.975])
        tables["effects"].append(
            dict(
                case=case,
                period=period,
                trial=trial,
                base=base,
                **delta,
                low60=low,
                high60=high,
            )
        )

    observed_parts = components({m: x["sharpe"] for m, x in observed.items()})
    sample_parts = components(samples)
    result = dict(case=case, period=period)
    for field, value in observed_parts.items():
        result[field] = value
        if field in ("total", "first", "layers", "interaction"):
            low, high = np.quantile(sample_parts[field], [0.025, 0.975])
            result[field + "_low"] = low
            result[field + "_high"] = high
    tables["decomposition"].append(result)


def rank(case, by, tables):
    for universe, prefix in (("all", ""), ("layered", "L"), ("unified", "U")):
        keep = [
            mode
            for mode in MODES
            if mode.startswith(prefix) and by[case, mode, "all"]["eligible"]
        ]
        keep.sort(key=lambda mode: -by[case, mode, "all"]["sharpe"])
        for i, mode in enumerate(keep, start=1):
            full = by[case, mode, "all"]
            post = by[case, mode, "post"]
            tables["ranking"].append(
                dict(
                    universe=universe,
                    rank=i,
                    count=len(keep),
                    **full,
                    recent=post["sharpe"],
                    recent_dd=post["drawdown"],
                    recent_annual=post["annual"],
                )
            )


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert not root.is_symlink() and root.name.isdigit()
    info = json.loads((root / "run.json").read_bytes())
    assert info["study"] == "cn_cross" and info["run"] == root.name
    assert info["references"] == verify("cn_cross")
    checks = read(root / "checks.csv")
    assert len(checks) == len(CASES) * len(MODES)
    assert {(x["case"], x["mode"]) for x in checks} == {
        (k, m) for k in CASES for m in MODES
    }
    reference = None
    if (root / "inputs.json").exists():
        reference = json.loads((root / "inputs.json").read_bytes())["days"][120:]
    tables = defaultdict(list)
    matrices = {}
    by = {}
    fields = "nav names gross effective weight weight3 largest".split()
    for c in checks:
        k, m = c["case"], c["mode"]
        folder = root / "accounts" / m / k
        daily = get(folder / "daily.csv.gz")
        days = [x["day"] for x in daily]
        if reference is None:
            reference = days
        assert days == reference and len(days) == 2417
        assert days == sorted(set(days)) and days[1216] == "2021-12-31"
        assert days[0] == "2017-01-03" and days[-1] == "2026-12-16"
        values = {f: np.array([float(x[f]) for x in daily]) for f in fields}
        assert np.isfinite(values["nav"]).all() and values["nav"].min() > 0
        record(tables, matrices, by, k, m, values, days)
        totals = summarize_trades(folder, m, k, c, tables)
        totals["reject_rate"] = sum(int(x["rejected"]) for x in daily) / sum(
            int(x["offered"]) for x in daily
        )
        assert (
            abs(totals["first_pnl"] + totals["add_pnl"] - values["nav"][-1] + INITIAL)
            < 1e-5
        )
    for row in tables["metrics"]:
        full = by[row["case"], row["mode"], "all"]
        row["eligible"] = int(full["drawdown"] >= -LIMIT)
    pairs = list(comparisons())
    assert len(pairs) == len(set(pairs)) == 53
    for k in CASES:
        for p, start in PERIODS:
            analyze(k, p, start, by, matrices, tables, pairs)
        rank(k, by, tables)
        print(k, len(tables["effects"]), flush=True)
    assert len(tables["decomposition"]) == 12 and len(tables["effects"]) == 636
    dest = root / "tables"
    dest.mkdir()
    with (dest / "sampling.json").open("x", encoding="utf-8") as f:
        json.dump(
            dict(
                modes=MODES,
                pairs=pairs,
                blocks=[BLOCK],
                draws=DRAWS,
                seed=SEED,
                script=digest(Path(__file__)),
                drawdown_limit=LIMIT,
                remaining_allocation="equal",
                sharpe_attribution="mean of both orders of the two changes",
            ),
            f,
            indent=2,
        )
    for name, rows in tables.items():
        write(dest / (name + ".csv"), rows)
        print(name, len(rows), flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
