"""Hand-checked synthetic panels for the portable cap80 selector."""

import numpy as np
import pytest

from studies.portable_selection.strategies.cap import choose, features


def _orthogonal(n):
    r = np.zeros((n, 60))
    rows = np.arange(n)
    r[rows, 2 * rows] = 1
    r[rows, 2 * rows + 1] = -1
    return r


def test_price_windows_gaps_and_currency_scale():
    close = np.full((1, 100), 10.0)
    close[0, 0] = 20
    close[0, 40:60] = 14
    scores = features(close, close, close)
    # The first TR in the 40-day window sees the preceding close of 14.
    expected = [[4 / 40 / 10, -10 / 20, (4 / 14) * np.sqrt(40 / 60)]]
    np.testing.assert_allclose(scores, expected)
    np.testing.assert_allclose(features(close * 7, close * 7, close * 7), scores)


def test_high_low_are_distinct_from_close():
    close = np.full((2, 100), 10.0)
    expected = [[0.3, -10 / 12, 0.0]] * 2
    np.testing.assert_allclose(features(close + 2, close - 1, close), expected)


def test_stable_feature_ties_and_original_row_indices():
    scores = np.zeros((12, 3))
    pick, order, points, fallback = choose(scores, _orthogonal(12))
    np.testing.assert_array_equal(points, np.arange(1, 13) * 18)
    np.testing.assert_array_equal(order, np.arange(12))
    np.testing.assert_array_equal(pick, np.arange(10))
    assert fallback == 0
    scores[:] = np.arange(12)[::-1, None]
    pick, order, points, _ = choose(scores, _orthogonal(12))
    np.testing.assert_array_equal(points, np.arange(12, 0, -1) * 18)
    np.testing.assert_array_equal(order, np.arange(11, -1, -1))
    np.testing.assert_array_equal(pick, np.arange(11, 1, -1))


def test_weighted_total_ties_use_security_order():
    scores = np.tile(np.arange(12)[:, None], (1, 3))
    scores[:3, 0] = [0, 2, 1]
    scores[:7, 1] = [6, 0, 1, 2, 3, 4, 5]
    _, order, points, _ = choose(scores, _orthogonal(12))
    assert points[0] == points[1] == 42
    assert list(order).index(0) < list(order).index(1)


def test_pairwise_missing_values_and_negative_correlation():
    r = _orthogonal(12)
    r[1] = r[2] = -r[0]
    r[1, 48:] = np.nan
    r[2, 47:] = np.nan
    r[3] = 0
    pick, _, _, fallback = choose(np.zeros((12, 3)), r)
    np.testing.assert_array_equal(pick, [0, 1, *range(4, 12)])
    assert fallback == 0


def test_exact_cap_is_eligible_and_correlation_with_any_pick_matters():
    r = _orthogonal(11)
    r[1] = 4 * r[0] + 3 * r[1]
    r[2] = r[1]
    pick, _, _, fallback = choose(np.zeros((11, 3)), r)
    np.testing.assert_array_equal(pick, [0, 1, *range(3, 11)])
    assert fallback == 0


def test_fallback_minimizes_worst_correlation_inside_shortlist_only():
    base, noise = _orthogonal(2)
    r = np.tile(base, (31, 1))
    r[29] = 5 * base + 3 * noise
    r[30] = noise
    pick, _, _, fallback = choose(np.zeros((31, 3)), r)
    np.testing.assert_array_equal(pick, [0, 29, *range(1, 9)])
    assert fallback == 9


def test_windows_and_coverage_are_explicit():
    with pytest.raises(ValueError):
        features(*(np.ones((12, 99)) for _ in range(3)))
    with pytest.raises(ValueError):
        choose(np.zeros((9, 3)), _orthogonal(9))
    with pytest.raises(ValueError):
        choose(np.zeros((10, 3)), np.zeros((10, 59)))
    pick, _, _, fallback = choose(np.zeros((10, 3)), np.full((10, 60), np.nan))
    np.testing.assert_array_equal(pick, np.arange(10))
    assert fallback == 9
