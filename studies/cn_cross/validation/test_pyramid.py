"""Layer triggers, risk caps, next-session checks and order aggregation."""

from datetime import date
from types import SimpleNamespace as NS
import pytest
from studies.cn_cross.strategies.pyramid import Ladder, Pyramid


def start(legs=None):
    return Ladder(date(2021, 1, 4), 2, 0.5, 1000, 400000, legs or [(20.0, 1000)])


def test_gate():
    t = start()
    assert not t.eligible("C", 20.999, None)
    assert t.eligible("C", 21, None)
    t.legs.append((22, 100))
    assert t.line == 23
    assert not t.eligible("C", 22.99, None)
    t.legs.extend([(23, 100), (24, 100)])
    assert not t.eligible("C", 1000, None)
    t = start()
    t.expired = True
    assert not t.eligible("C", 1000, None)


def test_cash():
    t = start()
    assert t.limits("C", 21, 16, 2101)[0] == 0
    assert t.limits("C", 21, 16, 2102)[0] == 100
    assert t.limits("C", 21, 16, 1e6)[0:2] == (1000, 17)
    assert t.limits("L", 21, 16, 1e6)[0:2] == (1000, 16)
    assert t.limits("O", 19, 16, 1e6)[1] == 16


def test_net_cap():
    t = start()
    assert t.limits("S", 21, 16, 1e6)[0] == 200
    assert t.limits("S", 20, 16, 1e6)[0] == 0
    assert t.limits("S", 25, 16, 1e6)[0] == 1000


@pytest.mark.parametrize("mode,expected", [("C", 1000), ("P", 100)])
def test_partial(mode, expected):
    a = Pyramid.__new__(Pyramid)
    a.mode = mode
    t = a.new_ticket(
        date(2021, 1, 4),
        NS(stop_distance=4, equity=400000),
        NS(requested=1000, filled=100, fill_price=20),
    )
    assert t.unit == expected and t.legs == [(20, 100)]


@pytest.mark.parametrize(
    "condition,why",
    [
        ("normal", "filled"),
        ("cash", "cash"),
        ("halt", "no_quote"),
        ("down", "price"),
        ("expired", "ex"),
        ("pool", "left_pool"),
    ],
)
def test_execution(condition, why):
    b = Pyramid.__new__(Pyramid)
    t = start()
    t.expired = condition == "expired"
    b.original = {"s": t}
    b.mode = "C"
    b.pool = set() if condition == "pool" else {"s"}
    b.waiting = {"s": (t.entry, 26, 20)}
    b.log = []
    position = NS(
        stop=16, shares=1000, entry_price=20, entry_shares=1000, entry_fee=10.0
    )
    b.a = NS(positions={"s": position}, cash=40.0 if condition == "cash" else 3500.0)
    bars = (
        {}
        if condition == "halt"
        else {"s": NS(open_price=19.0 if condition == "down" else 21.0)}
    )
    b.attempt(NS(date=lambda: date(2021, 1, 5)), bars)
    assert b.log[0]["reason"] == why and not b.waiting
    if why == "filled":
        assert (
            len(t.legs) == 2
            and position.shares == 1100
            and position.stop == pytest.approx(17.0105)
        )
        assert position.entry_price == pytest.approx((20000 + 2101.05) / 1100)
        assert b.a.cash == pytest.approx(3500 - 2101.05 * 1.0005)
    else:
        assert len(t.legs) == 1 and position.stop == 16


def test_budget_only_stop_and_lot_reduction():
    t = start()
    t.equity = 800000
    t.legs.append((21.0, 1000))
    # 3,000 shares after the purchase have total cost 63,000.
    qty, stop, *_ = t.limits("G", 22, 16, 1e6)
    assert qty == 1000 and stop == pytest.approx(55000 / 3000)
    assert t.limits("J", 22, 16, 1e6)[:2] == (0, 16)
    t.legs.pop()
    assert t.limits("J", 21, 16, 1e6)[:2] == (800, 16)
    assert t.limits("G", 21, 16, 2120)[:2] == (100, 16)
