"""Synthetic controls for the independent opening ledger."""

from types import SimpleNamespace

import numpy as np
import pytest

from studies.cn_cross.ashare.ledger import audit


STOCK = "600000.SSE"
DATES = ["2025-01-06", "2025-01-07", "2025-01-08", "2025-01-09"]


def _sample():
    px = np.zeros((124, 5))
    px[120] = [10, 11, 9, 10.5, 10000]
    # Suspended on ex-date. The previous mark adjusts to 8.4 per share.
    px[122] = [8.5, 9, 8, 8.8, 10000]
    px[123] = [9, 9.5, 8.5, 9, 20000]
    event = dict(
        cash="0.100025",
        bonus="0.1",
        transfer="0.15",
        rights="0",
        payment=DATES[3],
        listing=DATES[2],
        multiplier="0.8",
    )
    v = SimpleNamespace(
        days=[""] * 120 + DATES, px={STOCK: px}, events={STOCK: {121: event}}
    )
    buy = dict(
        day=DATES[0],
        signal="2025-01-03",
        symbol=STOCK,
        side="BUY",
        submitted=300,
        qty=200,
        price=10,
        commission=5,
        stamp=0,
        transfer=0.02,
        slippage=1,
    )
    missed = dict(
        day=DATES[1],
        signal=DATES[0],
        symbol=STOCK,
        side="SELL",
        submitted=250,
        qty=0,
        price=0,
    )
    sold = dict(
        day=DATES[2],
        signal=DATES[0],
        symbol=STOCK,
        side="SELL",
        submitted=250,
        qty=250,
        price=8.5,
        commission=5,
        stamp=1.06,
        transfer=0.02,
        slippage=1.06,
    )
    daily = [
        dict(
            day=DATES[0],
            cash=7993.98,
            mv=2100,
            receivable=0,
            nav=10093.98,
            holdings={STOCK: 200},
        ),
        dict(
            day=DATES[1],
            cash=7993.98,
            mv=2100,
            receivable=20.01,
            nav=10113.99,
            holdings={STOCK: 250},
        ),
        dict(
            day=DATES[2],
            cash=10111.84,
            mv=0,
            receivable=20.01,
            nav=10131.85,
            holdings={},
        ),
        dict(
            day=DATES[3], cash=10131.85, mv=0, receivable=0, nav=10131.85, holdings={}
        ),
    ]
    return v, daily, [buy, missed, sold]


def test_partial_buy_bonus_suspension_and_dividend_paid_after_exit():
    v, daily, orders = _sample()
    report = audit(v, daily, orders, initial=10000)
    assert report == dict(
        days=4, fills=2, actions=1, max_error=pytest.approx(0, abs=1e-8)
    )


def test_same_day_payment_and_partial_sale():
    v, daily, orders = _sample()
    v.events[STOCK][121]["payment"] = DATES[1]
    daily[1].update(cash=8013.99, receivable=0)
    orders[-1].update(qty=100, stamp=0.43, transfer=0.01, slippage=0.43)
    # Net proceeds of 844.13 on 100 shares. Retain 150 shares.
    daily[2].update(
        cash=8858.12, mv=1320, nav=10178.12, receivable=0, holdings={STOCK: 150}
    )
    daily[3].update(cash=8858.12, mv=1350, nav=10208.12, holdings={STOCK: 150})
    assert audit(v, daily, orders, 10000)["fills"] == 2


@pytest.mark.parametrize("key", ["cash", "mv", "nav", "receivable"])
def test_one_fen_error_is_detected(key):
    v, daily, orders = _sample()
    daily[2][key] += 0.01
    with pytest.raises(AssertionError, match=key):
        audit(v, daily, orders, 10000)


@pytest.mark.parametrize("key", ["commission", "stamp", "transfer", "slippage"])
def test_cost_must_be_charged_once(key):
    v, daily, orders = _sample()
    orders[-1][key] += 0.01
    with pytest.raises(AssertionError, match="cash"):
        audit(v, daily, orders, 10000)


def test_bad_holdings_and_quote_are_detected():
    v, daily, orders = _sample()
    daily[1]["holdings"][STOCK] = 200
    with pytest.raises(AssertionError, match="holdings"):
        audit(v, daily, orders, 10000)
    v, daily, orders = _sample()
    orders[0]["price"] = 10.005
    with pytest.raises(AssertionError, match="open"):
        audit(v, daily, orders, 10000)


def test_no_same_session_reversal_or_oversell():
    v, daily, orders = _sample()
    early = dict(orders[-1], day=DATES[0], signal="2025-01-03", price=10, qty=100)
    with pytest.raises(AssertionError, match="intraday"):
        audit(v, daily, [orders[0], early], 10000)
    orders[-1].update(qty=251, submitted=251)
    with pytest.raises(AssertionError, match="overnight"):
        audit(v, daily, orders, 10000)


def test_locked_bonus_and_order_ceiling_are_checked():
    v, daily, orders = _sample()
    v.events[STOCK][121]["listing"] = DATES[3]
    with pytest.raises(AssertionError, match="locked"):
        audit(v, daily, orders, 10000)
    orders[0]["submitted"] = 100
    with pytest.raises(AssertionError, match="overfill"):
        audit(v, daily, orders, 10000)
