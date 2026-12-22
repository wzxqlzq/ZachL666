"""Synthetic date boundaries and price units for adaptive exit limits."""

from types import SimpleNamespace

import numpy as np
import pytest

from studies.cn_cross.strategies.adaptive_signal import Signals, ceiling


def _inputs(closes, events=None):
    raw = np.ones((len(closes), 5))
    raw[:, :4] = np.array(closes)[:, None]
    return SimpleNamespace(px={"A": raw}, events={"A": events or {}})


def test_current_close_and_prior_close_gaps_no_future_leak():
    v = _inputs([100] * 20 + [105, 99, np.nan], {22: {"multiplier": "future"}})
    v.px["A"][0, 1:3] = [200, 1]  # Only this bar's close enters the first TR.
    signals = Signals(v)
    later = signals("A", 21)
    assert later == pytest.approx((11 / 20 / 99, -1 / 11))
    assert signals("A", 20) == pytest.approx((5 / 20 / 105, 1))
    assert signals("A", 21) is later
    with pytest.raises(ValueError, match="21 traded bars"):
        signals("A", 19)
    for i in (-1, 23):
        with pytest.raises(IndexError):
            signals("A", i)


def test_suspension_inside_window_and_at_end():
    v = _inputs(range(100, 124), {22: {"multiplier": "0.5"}})
    bars = v.px["A"]
    bars[[4, 22, 23]] = 0
    bars[1, 1:3] = [104, 98]  # Six units of intraday range, versus a one-unit gap.
    signals = Signals(v)
    with pytest.raises(ValueError):
        signals("A", 20)
    for i in (21, 22, 23):
        assert signals("A", i) == pytest.approx((26 / 20 / 121, 1))


def test_actions_rebased_chronologically_per_step_flat_path():
    v = _inputs(
        [11.1234567] * 10 + [10.38189292] * 10 + [7.0483952679],
        {20: {"multiplier": "0.678912345"}, 10: {"multiplier": "0.93333333333"}},
    )
    before = v.px["A"].copy()
    assert Signals(v)("A", 20) == (0, 0)
    np.testing.assert_array_equal(v.px["A"], before)


def test_event_on_suspended_date_applies_to_last_traded_bar_too():
    # The action rounds two distinct historical closes to the same ten digits.
    v = _inputs([10.0] * 20 + [10.0000000001, 0.0], {21: {"multiplier": "0.4"}})
    v.px["A"][21, 4] = 0
    signals = Signals(v)
    assert signals("A", 20)[1] == 1.0
    assert signals("A", 21) == (0, 0)


def test_modes_clips_and_joint_gate():
    args = 0.0175, 0.275  # Volatility score +0.5 and trend score +0.25.
    for mode, expected in zip(
        "FVTBW", (0.25, 0.265, 0.2575, 0.2725, 0.265), strict=True
    ):
        assert ceiling(0.25, mode, *args) == pytest.approx(expected)
    assert ceiling(0.25, "W", 0.04, 0.9) == 0.25
    assert ceiling(0.25, "W", 0.01, -0.4) == 0.25
    assert ceiling(0.25, "B", 0.08, -0.9) == 0.20
    assert ceiling(0.30, "W", 0.001, 0.9) == 0.32
    assert ceiling(0.25, "T", 0.015, -1.0) == pytest.approx(0.22)
    assert ceiling(0.25, "V", 0.001, -1.0) == pytest.approx(0.28)
    assert ceiling(0.25, "B", 0.025, 0.2) == 0.25
    with pytest.raises(ValueError):
        ceiling(0.25, "unknown", *args)
