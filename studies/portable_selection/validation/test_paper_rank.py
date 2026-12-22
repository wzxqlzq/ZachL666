"""Synthetic as-of checks for weekly paper selection."""

from datetime import date, timedelta

import numpy as np
import pytest

from studies.portable_selection.strategies.paper_rank import weekly_eight


def panel():
    start = date(2025, 1, 6)  # Synthetic Monday, ignoring holidays.
    days = [
        (start - timedelta(days=i)).isoformat()
        for i in range(147, 0, -1)
        if (start - timedelta(days=i)).weekday() < 5
    ]
    members = [f"{i:06d}.SZSE" for i in range(1, 301)]
    px = {s: np.full((len(days), 5), 10.0) for s in members}
    ref = {s: np.full(len(days), 10.0) for s in members}
    st = dict.fromkeys(members, 0)
    return days, start.isoformat(), members, px, ref, st


def test_prior_close_st_suspension_exits_short_history_and_symbol_ties():
    days, effective, m, px, ref, st = panel()
    st[m[0]] = np.r_[np.zeros(len(days) - 1), 1]
    px[m[1]][-1] = 0
    px[m[2]][:6] = np.nan  # Only 99 valid observations
    ends = {m[3]: effective}
    px[m[4]][7:12] = 0  # Exactly 100 valid observations
    st[m[5]] = np.r_[np.ones(len(days) - 1), 0]
    got = weekly_eight(days, effective, reversed(m), px, ref, st, ends)
    assert got == m[4:12]


def test_split_adjustment_uses_official_reference_and_preserves_inputs():
    days, effective, m, px, ref, st = panel()
    px[m[0]][-25:, :4] /= 2
    ref[m[0]][-25:] /= 2
    original = px[m[0]].copy()
    assert weekly_eight(days, effective, m, px, ref, st) == m[:8]
    np.testing.assert_array_equal(original, px[m[0]])
    ref[m[0]][-25] = 10
    assert weekly_eight(days, effective, m, px, ref, st) == m[1:9]


def test_aligned_returns_penalize_a_twin_before_the_eighth_pick():
    days, effective, m, px, ref, st = panel()
    # All have the same ATR, end/high and drawdown. The first two move
    # together. The remaining stocks move up once on distinct sessions.
    for j, s in enumerate(m[:10]):
        move = -20 + max(0, j - 1)
        px[s][move:, :4] = 11
        ref[s][move + 1 :] = 11
    for s in m[10:]:
        st[s] = 1
    assert weekly_eight(days, effective, m, px, ref, st) == [m[0], *m[2:9]]


def test_fail_closed_on_leaked_sessions_incomplete_members_and_bad_quotes():
    days, effective, m, px, ref, st = panel()
    with pytest.raises(ValueError, match="later trading week"):
        weekly_eight(days, days[-1], m, px, ref, st)
    with pytest.raises(ValueError, match="cutoff"):
        weekly_eight(days[:-1], effective, m, px, ref, st)
    with pytest.raises(ValueError, match="300 distinct"):
        weekly_eight(days, effective, [m[0], *m[:-1]], px, ref, st)
    with pytest.raises(ValueError, match="missing CSI300"):
        weekly_eight(days, effective, m, {}, ref, st)
    ref[m[0]][-1] = 0
    with pytest.raises(ValueError, match="reference price"):
        weekly_eight(days, effective, m, px, ref, st)
    px[m[0]][-1, 3] = np.nan
    with pytest.raises(ValueError, match="partially missing"):
        weekly_eight(days, effective, m, px, ref, st)
