"""Synthetic checks of cutoff semantics, stable ranks and simultaneous bands."""

from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from studies.cn_cross.validation import pursuit_stats as ps


def _dates():
    dates = []
    for year in range(2017, 2027):
        count = 243 if year <= 2020 else 245 if year == 2021 else 240
        dates.extend(
            (date(year, 1, 1) + timedelta(days=i)).isoformat() for i in range(count)
        )
    dates[1216] = "2021-12-31"
    return dates


def test_choice_uses_training_history_only():
    days = _dates()
    r = np.resize([0.004, -0.003], len(days))
    slow = r.copy()
    slow[1217:] -= 0.0005
    fast = r.copy()
    fast[:1217] -= 0.0002
    fast[1217:] += 0.003
    series = {"z": slow, "a": slow.copy(), "fast": fast}
    selected, first, next_year, *_, joined = ps._walk(series, days, "fast", "z")
    assert selected["chosen"] == first["chosen"] == "z"
    assert selected["post_rank"] == 2 and first["post_rank"] == 2
    assert selected["train_end"] == "2021-12-31" and selected["days"] == 1200
    assert next_year["chosen"] == "fast" and next_year["train_end"] == days[1456]
    expected = np.r_[slow[1217:1457], fast[1457:]]
    np.testing.assert_allclose(joined["post_sharpe"], ps.sharpe(expected))
    np.testing.assert_allclose(joined["post_total"], np.prod(1 + expected) - 1)
    assert selected["focus_sharpe"] == selected["post_sharpe"]
    assert selected["base_sharpe"] > selected["post_sharpe"]


def test_first_day_drawdown_cannot_be_ignored():
    days = _dates()
    bad = np.resize([0.005, 0.006], len(days))
    bad[0] = -0.31
    good = np.resize([-0.001, 0.001], len(days))
    assert ps._pick({"bad": bad, "good": good}, 1217)[:2] == ("good", 1)
    rows = ps._walk({"bad": bad}, days, "bad", "bad")
    assert not rows[0]["chosen"] and rows[0]["eligible"] == 0
    assert rows[-1]["post_sharpe"] is None


def test_bands_preserve_pairing_across_batches(monkeypatch):
    rng = np.random.default_rng(235)
    returns = {m: rng.normal(0.0004, 0.01, 2417) for m in ["x", "B_FS", "B_F05", "y"]}
    returns["y"][0] = -0.4
    monkeypatch.setattr(ps, "BATCH", 2)
    tables = defaultdict(list)
    ps.validate(returns, _dates(), tables)
    assert len(tables["walk"]) == 7
    rows = tables["bands"]
    assert [x["trial"] for x in rows] == ["x", "B_F05", "y"]
    draws = ps.resample(np.column_stack(list(returns.values())), ps.BLOCK)
    diffs = draws[[0, 2, 3]] - draws[1]
    centered = diffs - np.array([x["delta"] for x in rows])[:, None]
    radius = np.quantile(np.abs(centered).max(axis=0), 0.95)
    for row, pair in zip(rows, diffs, strict=True):
        assert row["count"] == 3
        np.testing.assert_allclose(row["radius"], radius)
        np.testing.assert_allclose(
            [row["sim_low"], row["sim_high"]],
            [row["delta"] - radius, row["delta"] + radius],
        )
        np.testing.assert_allclose(
            [row["low60"], row["high60"]], np.quantile(pair, [0.025, 0.975])
        )
