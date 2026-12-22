"""Check that the transfer study only perturbs the intended ranking parameter."""

import numpy as np

from studies.portable_selection.experiments.transfer_ranks import (
    VARIANTS,
    Ranking,
    variants,
    vary_shortlist,
)
from studies.portable_selection.strategies.cap import choose, select_points


def test_reference_and_tilted_ranks_match_frozen_selector():
    rng = np.random.default_rng(80)
    scores = rng.integers(1, 1000, (70, 3), dtype=np.uint16)
    scores[10:18] = scores[3]
    returns = rng.normal(size=(70, 60))
    returns[:12, :15] = np.nan
    actual = variants(scores, returns)
    assert set(actual) == set(VARIANTS)
    order = np.argsort(scores, axis=0, kind="stable")
    rank = 1 + np.argsort(order, axis=0, kind="stable")
    for key, weight in [("ref", 10), ("atr0", 0), ("atr8", 8), ("atr12", 12)]:
        if weight in (0, 10):
            expected = choose(scores, returns, omit_atr=weight == 0)
        else:
            expected = select_points(rank @ np.array([weight, 4, 4]), returns)
        np.testing.assert_array_equal(actual[key][0], expected[0])
        assert actual[key][1] == expected[3]
    for key, (picks, _) in actual.items():
        assert len(set(picks)) == VARIANTS[key].slots
    np.testing.assert_array_equal(actual["n8"][0], actual["ref"][0][:8])
    np.testing.assert_array_equal(actual["n12"][0][:10], actual["ref"][0])


def test_changed_correlation_limit_and_stable_fallback():
    scores = np.zeros((32, 3))
    returns = np.zeros((32, 60))
    indices = np.arange(30)
    returns[indices, 2 * indices] = 1
    returns[indices, 2 * indices + 1] = -1
    returns[1] = 0.75 * returns[0] + np.sqrt(1 - 0.75**2) * returns[1]
    returns[2] = 0.85 * returns[0] + np.sqrt(1 - 0.85**2) * returns[2]
    actual = variants(scores, returns)
    assert actual["corr70"][0].tolist()[:2] == [0, 3]
    assert actual["ref"][0].tolist()[:3] == [0, 1, 3]
    assert actual["corr90"][0].tolist()[:3] == [0, 1, 2]
    returns[:30] = np.nan
    ref, order, _, fallback = choose(scores, returns)
    same, count = vary_shortlist(order, returns, Ranking())
    np.testing.assert_array_equal(same, ref)
    assert count == fallback == 9
    expanded, count = vary_shortlist(order, returns, VARIANTS["n12"])
    np.testing.assert_array_equal(expanded, np.arange(12))
    assert count == 11
