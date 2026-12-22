"""Boundary conditions for a single fill and independent attribution."""

from datetime import date
from types import SimpleNamespace
import pytest
from studies.cn_cross.strategies.refill import Original, Refill
from studies.cn_cross.validation.refill_stats import attribution

DAY = date(2023, 10, 10)


def ticket():
    return Original(DAY, 1000, 100, 20.0, 19.0, 1000.0)


def test_capacity():
    t = ticket()
    assert t.capacity == 900.0
    assert t.quote(20.0, 1000000)[0] == 900
    assert t.quote(22.0, 1000000)[0] == 300
    assert t.quote(22.0, 2200)[0] == 0
    assert t.quote(22.0, 2202)[0] == 100
    assert t.quote(30.0, 1000000)[0] == 0


def test_close_filters():
    t = ticket()
    prior = [SimpleNamespace(high_price=21)] * 55
    assert not t.eligible("base", 22, prior)
    assert not t.eligible("refill", 21, prior)
    assert t.eligible("refill", 21.01, prior)
    assert not t.eligible("ready", 19.99, prior)
    assert t.eligible("ready", 20, prior)
    t.expired = True
    assert not t.eligible("refill", 22, prior)


@pytest.mark.parametrize(
    "condition,expected",
    [
        ("normal", "filled"),
        ("ex", "ex"),
        ("remove", "left_pool"),
        ("halt", "no_quote"),
        ("down", "price"),
        ("none", "cash"),
    ],
)
def test_execute_preserves_first_trade(condition, expected):
    f = Refill.__new__(Refill)
    f.original = {"s": ticket()}
    f.waiting = {"s": (DAY, 23, 22)}
    f.pool = set() if condition == "remove" else {"s"}
    pos = SimpleNamespace(
        entry_time=SimpleNamespace(date=lambda: DAY),
        entry_price=20,
        stop=19,
        shares=100,
        entry_shares=100,
        entry_fee=1.0,
    )
    f.a = SimpleNamespace(
        positions={"s": pos}, cash=0.0 if condition == "none" else 2500.0
    )
    f.log = []
    if condition == "ex":
        f.original["s"].expired = True
    bar = SimpleNamespace(open_price=18.0 if condition == "down" else 21.0)
    f.attempt(
        SimpleNamespace(date=lambda: date(2023, 10, 11)),
        {} if condition == "halt" else {"s": bar},
    )
    assert f.log[0]["reason"] == expected
    assert pos.stop == 19 and not f.waiting
    if expected == "filled":
        assert pos.shares == 200 and f.original["s"].added
        assert not f.original["s"].eligible("ready", 23, [])
        assert pos.entry_price == pytest.approx((20 + 21 * 1.0005) / 2)
        assert f.a.cash == pytest.approx(2500 - 100 * 21 * 1.0005**2)
    else:
        assert pos.shares == 100 and not f.original["s"].added


def test_account_opportunity_cost():
    base = {
        ("a", "1"): dict(profit=10, exit="3", first_px="1"),
        ("b", "1"): dict(profit=20, exit="3", first_px="1"),
    }
    new = {("a", "1"): dict(profit=13, first=8, extra=5, exit="3", first_px="1")}
    for r in [*base.values(), *new.values()]:
        r.update(initial=100, added=0)
    result, _ = attribution(new, base, "1", "all", 100, 100, {})
    assert result["extra"] == 0.05 and result["total"] == pytest.approx(-0.17)
