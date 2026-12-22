"""Synthetic calendar and return-path checks for expanding selection."""

from datetime import date, timedelta

import numpy as np
import pytest

from studies.cn_cross.validation.overfit_walk import FIXED, _choose, walk


def _panel():
    days = [
        (date(y, 1, 1) + timedelta(days=i)).isoformat()
        for y in range(2017, 2027)
        for i in range(100 if y != 2026 else 64)
    ]
    r = np.resize([0.003, -0.002], len(days))
    panel = {k: r.copy() for k in reversed(list(FIXED.values()))}
    panel[FIXED["focus"]][340:400] += 0.002
    panel[FIXED["focus"]][400:] -= 0.0001
    return panel, days


def test_window_boundaries_tie_breaks_and_forward_only_choices():
    panel, days = _panel()
    rows, summary = walk(panel, days)
    assert len(rows) == 13 and len(summary) == 5
    by = {(x["gap"], x["year"]): x for x in rows}
    first = by[0, 2020]
    assert first["ties"] == 4 and first["chosen"] == min(panel)
    assert first["train_end"] == days[299]
    assert (60, 2020) not in by
    assert by[60, 2021]["train_end"] == days[339]
    assert by[60, 2021]["chosen"] == min(panel)
    assert by[0, 2021]["chosen"] == FIXED["focus"]
    assert by[0, 2021]["rank"] == 4
    assert by[0, 2021]["base_rank"] == 1
    assert by[0, 2026]["days"] == 64
    assert by[0, 2026]["end"] == days[-1]
    panel[FIXED["focus"]][400:] += 0.001
    changed = walk(panel, days)[0]
    for x, y in zip(rows, changed, strict=True):
        if x["year"] <= 2021:
            for field in ("chosen", "pre_sharpe", "ties", "eligible"):
                assert x[field] == y[field]


def test_stitched_return_and_fixed_scores_use_all_test_days_once():
    panel, days = _panel()
    rows, summary = walk(panel, days)
    for item in summary:
        part = [
            x
            for x in rows
            if x["gap"] == item["gap"] and x["year"] >= item["start_year"]
        ]
        assert item["days"] == sum(x["days"] for x in part)
        assert item["years"] == len(part)
        assert item["ret"] == pytest.approx(np.prod([1 + x["ret"] for x in part]) - 1)
        for name, k in FIXED.items():
            r = panel[k][-item["days"] :]
            assert item[f"{name}_sharpe"] == pytest.approx(
                r.mean() / r.std(ddof=1) * np.sqrt(252)
            )


def test_training_drawdown_filter_includes_first_day_and_allows_boundary():
    series = np.resize([0.005, 0.006], 500)
    series[0] = -0.31
    boundary = series.copy()
    boundary[0] = -0.30
    boundary[1:] -= 0.001
    key, choice = _choose({"a": series, "b": boundary})
    assert key == "b" and choice["eligible"] == 1
    assert choice["pre_drawdown"] == pytest.approx(-0.30)
    with pytest.raises(ValueError, match="No training path"):
        _choose({"a": series})
