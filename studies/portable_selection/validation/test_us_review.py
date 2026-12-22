"""Synthetic US terminal marks. No look-ahead into unpaid liquidation amounts."""

from datetime import date, timedelta

import numpy as np
import pytest

from studies.portable_selection.experiments.us_review import consideration, revalue


def event():
    return dict(
        last_trade="2021-03-12",
        end_exclusive="2021-03-15",
        settlement="2021-03-17",
        terminal_type="conversion_open_proxy",
        fixed_cash="4",
        ratio="0.5",
        successor_open="20",
        recovery="14",
    )


def test_cash_and_stock_proxy_only_at_settlement():
    x = event()
    assert consideration(x, "2021-03-16", []) is None
    assert consideration(x, "2021-03-17", []) == 14
    with pytest.raises(AssertionError):
        consideration(dict(x, recovery="13"), "2021-03-17", [])


def test_yhoo_uses_payments_through_window_end_only():
    x = dict(event(), ratio="", terminal_type="liquidation_paid_only", recovery="0")
    payments = [("2021-03-18", 5.0), ("2021-03-20", 1.0)]
    assert consideration(x, "2021-03-17", payments) == 0
    assert consideration(x, "2021-03-19", payments) == 5
    assert consideration(x, "2021-03-20", payments) == 6


def test_breakout_uses_its_own_horizon_and_preserves_price_scale():
    # Artificial calendar. Settlement falls just outside open20 but inside break20.
    days = [str(date(2021, 3, 1) + timedelta(days=i)) for i in range(61)]
    ev = dict(event(), settlement=days[21])
    stop = np.ones((3, 1, 1), bool)
    p = dict(
        names=["test"],
        days=days,
        starts=np.array([0]),
        nxt=np.array([5]),
        breakout=np.array([[2]]),
        flags=stop,
        stale=stop,
        stopped=stop,
        returns=np.full((3, 1, 1), 0.10),
    )
    values, applied = revalue(p, {"test": ev}, {"test": 11.0}, {})
    np.testing.assert_allclose(values[:, 0, 0], [0.10, 0.40, 0.40])
    assert applied[:, 0, 0].tolist() == [False, True, True]
    assert np.all(p["returns"] == 0.10)
