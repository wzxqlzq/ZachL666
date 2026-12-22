"""Safety checks for as-of timing, calendar denominators and local execution screens."""

import numpy as np
from studies.portable_selection.experiments.panel import aligned, identify, opening


def test_causal_prices_even_across_actions():
    n = 201
    ts = np.delete(np.arange(n), [6, 9])
    close = (100 + ts / 10.0).astype(float)
    px = np.column_stack((close, close + 1, close - 1, close))
    baseline = identify(ts, px, [(108, 0.99)], np.array([111, 121]))
    px[ts >= 121] *= 3
    changed = identify(ts, px, [(108, 0.99), (121, 3.0)], np.array([111, 121]))
    np.testing.assert_array_equal(baseline[2], changed[2])
    assert identify(ts, px, [], np.array([100])) is None


def test_aligned_pairs_do_not_bridge_suspensions():
    ret = aligned(
        6, np.array([0, 1, 3, 4, 5]), np.array([10, 11, 12, 6, 6]), [(3, 0.5)]
    )
    assert np.isnan(ret[[0, 2, 3]]).all()
    np.testing.assert_allclose(ret[[1, 4, 5]], [0.1, 0, 0])


def test_buy_filters():
    op = np.array([1020, 1021, 1100, 1099, 999, 880, 1020])
    n = len(op)
    st = np.zeros(n)
    st[-1] = 1
    a = opening("600000.SSE", np.arange(n), op, np.full(n, 1000), st, 4)
    assert a.tolist() == [2, 1, 0, 1, 2, 0, 0]
    a = opening("302132.SZSE", np.arange(n), op, np.full(n, 1000), st, 2)
    assert a.tolist() == [2, 1, 1, 1, 2, 2, 0]


def test_no_pre_event_repricing_and_no_stale_close_as_current():
    ts = np.delete(np.arange(130), 111)
    p = np.ones((129, 4)) * 5
    p[ts < 110] *= 2
    w, j, x, *_ = identify(ts, p, [(110, 0.5)], np.array([111, 112, 113]))
    assert w.tolist() == [0, 2] and j.tolist() == [110, 111]
    np.testing.assert_allclose(x, [[0, -1, 0]] * 2)
