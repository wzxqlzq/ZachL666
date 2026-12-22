import numpy as np
import pytest
from studies.portable_selection.strategies.universe import select_pool
from studies.portable_selection.strategies.cap import choose, select_points


def test_mask_liquidity_scale():
    v = np.ones((250, 7))
    tickers = ["G", "F", "E", "D", "C", "B", "A"]
    t = v.copy()
    t[:51, 1] = 0
    t[:50, 2] = np.nan
    a = v * np.arange(7, 0, -1)
    c = v * np.array([99, 88, 1, 2, 7, 9, 10])
    mask = np.array([False] + [True] * 6)
    assert select_pool(tickers, c, v, t, a, mask) == ["C", "D", "E"]
    assert select_pool(tickers, c, v, t, a, mask, limit=2) == ["C", "D"]
    v[-1, 4] = 0
    assert select_pool(tickers, c, v, t, a, mask) == ["D", "E"]
    assert select_pool(tickers, c, v, t * 0, a, mask) == []
    with pytest.raises(ValueError):
        select_pool(tickers, c[:249], v, t, a, mask)


def test_ties():
    v = np.ones((250, 4))
    assert select_pool(["Z", "D", "A", "B"], v, v, v, v, np.ones(4, bool), limit=1) == [
        "A"
    ]


def test_same_scope_scores():
    rng = np.random.default_rng(2048)
    scores = rng.normal(size=(110, 3))
    returns = rng.normal(size=(110, 60))
    selected, _, points, _ = choose(scores, returns)
    np.testing.assert_array_equal(select_points(points, returns)[0], selected)
