"""Independent direct calculations for the paired interval report."""

from datetime import date, timedelta

import numpy as np
import pytest

from studies.atr_profit.experiments.paired_stats import (
    VARIANTS,
    _bootstrap_sharpes,
    analyze,
)


@pytest.mark.parametrize("n", [120, 131])
def test_circular_moments_match_direct_indexing(n):
    r = np.random.default_rng(4).normal(0.0004, 0.01, (n, 3))
    starts = np.random.default_rng(13).integers(n, size=(211, (n + 59) // 60))
    sampled = r[((starts[:, :, None] + np.arange(60)) % n).reshape(211, -1)[:, :n]]
    direct = np.sqrt(252) * sampled.mean(axis=1) / sampled.std(axis=1, ddof=1)
    np.testing.assert_allclose(
        _bootstrap_sharpes(r, reps=211, seed=13), direct, atol=1e-10
    )


def _fixture():
    days = [(date(2022, 1, 1) + timedelta(days=j)).isoformat() for j in range(-90, 97)]
    rng = np.random.default_rng(15)
    curves = {}
    for initial in (1, 2):
        for mode in ("auction", "guard02"):
            for variant in VARIANTS:
                r = rng.normal(0.0002, 0.01, len(days))
                curves["main", initial, variant, mode] = np.r_[1, (1 + r).cumprod()]
    return curves, days


def test_paired_intervals_cutoff_and_annualization():
    curves, days = _fixture()
    curves["stress", 1, "plain", "auction"] = np.array([0])
    rows = analyze(curves, days)
    assert len(rows) == 20
    row = next(
        x
        for x in rows
        if x["init"] == 2 and x["mode"] == "guard02" and x["contrast"] == "both-lock"
    )
    a, b = [curves["main", 2, k, "guard02"] for k in ("both", "lock")]

    def sharpe(nav):
        r = nav[1:] / nav[:-1] - 1
        return r.mean() / r.std(ddof=1) * np.sqrt(252)

    assert row["d_early"] == pytest.approx(sharpe(a[:91]) - sharpe(b[:91]))
    assert row["d_late"] == pytest.approx(sharpe(a[90:]) - sharpe(b[90:]))
    assert row["d_sharpe"] == pytest.approx(sharpe(a) - sharpe(b))
    assert row["d_cagr"] == pytest.approx(a[-1] ** (252 / 187) - b[-1] ** (252 / 187))
    assert len({x["critical"] for x in rows}) == 1
    assert row["sim_hi"] - row["sim_lo"] == pytest.approx(
        2 * row["se"] * row["critical"]
    )
    assert row["lo"] <= row["hi"]
    assert (row["block"], row["reps"], row["seed"]) == (60, 5000, 20261222)


def test_identical_arms_and_bad_inputs():
    curves, days = _fixture()
    shared = dict.fromkeys(curves, next(iter(curves.values())))
    for row in analyze(shared, days):
        for k in ("lo", "hi", "sim_lo", "sim_hi", "d_sharpe", "d_cagr"):
            assert row[k] == 0.0
    with pytest.raises(ValueError, match="chronological"):
        analyze(curves, list(reversed(days)))
    with pytest.raises(ValueError, match="initial NAV"):
        analyze(curves, days[1:])
    curves.popitem()
    with pytest.raises(ValueError, match="20 pre-specified"):
        analyze(curves, days)
