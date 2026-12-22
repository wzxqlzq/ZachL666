import numpy as np
from studies.portable_selection.strategies.universe import cycle, rebalance, Universe
from studies.portable_selection.experiments.universe_data import factors


def test_review():
    s = Universe(limit=2)
    assert cycle("2019-01-02", s) == cycle("2019-06-28", s) != cycle("2019-07-01", s)
    v = dict(
        count=np.array([249, 231, 208, 200, 180]),
        a250=np.array([2, 4, 3, 1, 5]),
        f250=np.array([4, 2, 1, 3, 5]),
    )
    assert list(rebalance(np.ones(5, bool), v, s)) == [0, 3]
    assert list(rebalance(np.ones(5, bool), v, Universe(limit=2, keep=1))) == [1, 2]


def test_past_only():
    s = np.ones((251, 3))
    s[:, 0] = 2
    c = np.ones((53, 3))
    v = factors(s, s, c, 250, 51)
    s[250, :] = 1e8
    c[52, :] = 2
    second = factors(s, s, c, 250, 51)
    for k, x in v[-1].items():
        np.testing.assert_array_equal(x, second[-1][k])
