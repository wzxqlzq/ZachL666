"""Paid and waived CN rights, ex-date accounting, sale locks and ledger checks."""

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from vnpy_research.data.actions import Action
from vnpy_research.portfolio import Position
from studies.cn_cross.strategies.front import Leg
from studies.cn_cross.strategies.pursuit import Holding
from .book import CASES
from .paired import policy
from .pool_rights import RightsBook, audit
from .test_ledger import STOCK, DATES, _sample


@pytest.mark.parametrize("cash,extra,cost", [(225, 50, 225), (224.99, 0, 0)])
def test_position_cost_and_lock(cash, extra, cost):
    record, subscribe, ex, listing = map(date.fromisoformat, DATES)
    issue = Action(
        STOCK, record, ex, 0.8, rights=0.253, price=4.5,
        subscribe=subscribe, listing=listing,
    )
    market = SimpleNamespace(actions={ex: [issue]}, terminals={})
    b = RightsBook(
        market, None, policy("30A-26-VH"), [], None, None, CASES["auction"]
    )
    a = b.account
    a.cash = cash
    a.positions[STOCK] = pos = Position(
        STOCK, 200, datetime.fromisoformat(DATES[0]), 10, 0, 8
    )
    a.marks[STOCK] = 10.5
    b.trades[STOCK] = trade = Holding(DATES[0], 10000, 1, bought=2000)
    trade.layers.append(Leg(DATES[0], 200, 10, 8, -2000))
    b.actions.close(record)
    b.settle(subscribe, DATES[1])
    assert a.cash == cash - cost and a.receivable == cost
    assert pos.shares == 200 and pos.rights_cost == 0
    b.settle(ex, DATES[2])
    assert pos.shares == trade.layers[0].qty == 200 + extra
    assert pos.locked_until == (listing if extra else None)
    assert pos.rights_cost == cost and a.receivable == 0
    assert a.cash == cash - cost and trade.bought == 2000 + cost
    assert trade.layers[0].stop == pos.stop == 6.4
    assert a.marks[STOCK] == 8.4
    b.close_trade(STOCK, "")
    assert b.done[0]["net"] == pytest.approx((200 + extra) * 8.4 - 2000 - cost)


def _rights_sample(paid=True):
    v, _, tape = _sample()
    v.events[STOCK] = {
        122: dict(
            record=DATES[0], subscribe=DATES[1], listing=DATES[3],
            multiplier="0.8", rights="0.253", price="4.5",
            cash="0", bonus="0", transfer="0",
        )
    }
    initial = 10000 if paid else 2100
    cost, qty = (225, 250) if paid else (0, 200)
    cash = initial - 2006.02
    after = cash - cost
    buy = tape[0]
    sell = dict(
        buy, day=DATES[3], signal=DATES[1], side="SELL", price=9,
        submitted=qty, qty=qty,
    )
    daily = []
    for d, balance, n, mv, due in (
        (DATES[0], cash, 200, 2100, 0),
        (DATES[1], after, 200, 2100, cost),
        (DATES[2], after, qty, qty * 8.8, 0),
        (DATES[3], after + qty * 9 - 6.02, 0, 0, 0),
    ):
        daily.append(dict(
            day=d, cash=balance, mv=mv, receivable=due, nav=balance + mv + due,
            holdings={STOCK: n} if n else {},
        ))
    return v, daily, [buy, sell], {}, initial


@pytest.mark.parametrize("paid", [True, False])
def test_independent_subscription_audit(paid):
    result = audit(*_rights_sample(paid))
    assert result["rights"] == 1 and result["subscribed"] == int(paid)
    assert result["paid"] == (225 if paid else 0)
    assert result["actions"] == 1 and result["fills"] == 2


def test_prepayment_and_lock_checked():
    args = _rights_sample()
    args[1][1]["receivable"] += 0.01
    with pytest.raises(AssertionError, match="receivable"):
        audit(*args)
    args = _rights_sample()
    args[2][-1].update(day=DATES[2], price=8.5)
    with pytest.raises(AssertionError, match="locked"):
        audit(*args)


def test_without_rights_keeps_terminal_audit():
    result = audit(*_sample(), {}, initial=10000)
    assert result["rights"] == result["subscribed"] == result["paid"] == 0
    assert result["actions"] == 1 and result["fills"] == 2
