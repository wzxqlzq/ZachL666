"""Information barriers, opening-price gates and cash checks for single-entry CN orders."""

from types import SimpleNamespace
import numpy as np
import pytest
from studies.cn_cross.ashare.book import (
    Terms,
    CalendarTerms,
    CASES,
    AShareBook,
    buy_price,
    fill_amount,
    affordable,
    required,
    fee,
)
from studies.cn_cross.ashare.replay import run

S = "600000.SSE"
D = "2025-07-22"
T = Terms(10.0, 9.0, 11.0, False, 100000.0)


def test_run_rejects_other_markets_before_access():
    with pytest.raises(ValueError):
        run(None, None, None, None, None, "US")


def test_open_limit_never_uses_intraday_reopen():
    for side, px, tag in [("BUY", 11.0, "up_limit"), ("SELL", 9.0, "down_limit")]:
        assert fill_amount(S, side, 2000, 2000, T, px, px, 0.01) == (0, tag)
    assert fill_amount(S, "SELL", 2000, 2000, T, 10, 9, 0.01) == (1000, "partial")
    assert fill_amount(S, "BUY", 2000, 0, T, 10.3, 10.2, 0) == (0, "above_bid")
    assert fill_amount(S, "BUY", 2000, 0, T, 0, 11, 0) == (0, "no_quote")
    assert fill_amount(S, "SELL", 2000, 2000, T, 10, 9, 0, True) == (0, "locked")


def test_median_only_preceding_trades():
    px = np.ones((30, 5)) * 30000
    px[2:6, 4] = 0
    refs = {S: np.tile([10.0, 0.0], (30, 1))}
    v = SimpleNamespace(days=[D] * 30, px={S: px})
    terms = CalendarTerms(v, refs).get(S, 28)
    px[28:] = 0
    assert terms == CalendarTerms(v, refs).get(S, 28)
    assert terms.median == 30000 and buy_price(terms, 2) == 10.20


def test_submitted_cash_is_not_reused():
    b = AShareBook.__new__(AShareBook)
    b.account = SimpleNamespace(cash=12000.0)
    other = "600001.SSE"
    b.i = 1
    b.exec = CASES["auction"]
    b.terms = SimpleNamespace(get=lambda s, i: T)
    b.pool = [set(), {S, other}]
    b.buys = {s: ("2025-07-21", 1e7, 0.10) for s in b.pool[1]}
    b.p = {"caps": [0.3], "gap": None, "budget": 0}
    b.prev = 1e7
    b.trades = {}
    tickets, _ = b.buys_before_open(D, {})
    assert [x["submitted"] for x in tickets] == [1000, 0]
    assert sum(x["reserved"] for x in tickets) <= 12000
    with pytest.raises(ValueError):
        b.buys_before_open(D, {}, {S: (10.0, 12.0, 11.0)})


def test_costs_include_children_and_slippage():
    q = affordable(S, D, 1000000, 11005, 11.0, 0.0005)
    assert q == 900 and required(S, D, q, 11.0, 0.0005) < 11005
    assert fee(S, D, "BUY", 1000100, 10.0, 0.0005)["commission"] == 5005.0
