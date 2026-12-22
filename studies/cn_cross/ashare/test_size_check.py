"""Synthetic tests for pre-auction reservations and closing diversification."""

import pytest

from studies.cn_cross.ashare.size_check import Position, _cuts, _weights


def test_failed_bid_still_locks_cash_and_heat():
    ticket = dict(
        symbol="600000.SSE",
        day="2025-07-22",
        limit=10.0,
        atr=0.5,
        qty=0,
        target=500,
        submitted=200,
        reserved=2006.02,
        risk=200.0,
        reason="cash",
    )
    stats = _cuts(ticket, 500, 320.0, 2200.0, 0.0005)
    assert stats["budget_cut_value"] == 2000.0
    assert stats["cash_cut_value"] == 1000.0
    assert stats["reserved"] == 2006.02 and stats["requested_risk"] == 200.0
    assert stats["fills"] == 0
    with pytest.raises(AssertionError):
        _cuts(ticket, 500, 320.0, 2000.0, 0.0005)
    with pytest.raises(AssertionError):
        _cuts(ticket, 500, 199.0, 2200.0, 0.0005)
    with pytest.raises(AssertionError):
        _cuts(dict(ticket, reserved=0.0), 500, 320.0, 2200.0, 0.0005)


def test_concentration_uses_invested_weights_and_top_name_uses_nav():
    a, b = Position(300, 10.0, 9.0), Position(100, 10.0, 9.0)
    metrics = _weights({"a": a, "b": b}, 10000.0)
    assert metrics["effective"] == pytest.approx(1.6)
    assert metrics["top1"] == 0.3 and metrics["gross"] == 0.4
    assert _weights({}, 10000.0)["effective"] == 0.0


def test_overnight_risk_after_split_and_pending_exit():
    pos = Position(100, 10.0, 8.0)
    pos.update([10, 11, 10, 10, 1000], 0.1)
    assert pos.risk() == pytest.approx(10.0)
    pos.adjust(dict(multiplier="0.5", bonus="1", transfer="0"))
    assert pos.qty == 200 and pos.risk() == pytest.approx(10.0)
    pos.update([5, 5, 4, 4, 1000], 0.1)
    assert pos.pending and pos.risk() == 0.0
    pos.update([5, 8, 4, 6, 1000], 0.1)
    assert pos.risk() == pytest.approx(210.0)
