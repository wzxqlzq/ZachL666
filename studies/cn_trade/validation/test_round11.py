from datetime import datetime
from types import SimpleNamespace
import pytest
from vnpy_research.portfolio import Account
from vnpy_research.strategies import Signal
from studies.cn_trade.strategies.round11 import execute, CreditBroker
from studies.cn_trade.validation.audit_round11 import concentration
from studies.cn_trade.validation.test_round10 import setup_fill


@pytest.mark.parametrize("start,expected", [(2, 98.051), (3, 96)])
def test_layers(start, expected):
    x, p, a = setup_fill(11000)
    assert execute(x, p, a, 102, True, start, False)[:2] == ("partial", 100)
    assert p.stop == pytest.approx(expected) and x.layers == 2
    assert execute(x, p, a, 103, True, start, False)[1] == 0 and x.layers == 2
    assert execute(x, p, a, 103, True, start, True)[:2] == ("full", 1000)
    assert p.stop == pytest.approx(99.0515) and a.cash < 0 and x.layers == 3
    assert execute(x, p, a, 104, True, start, True)[1] == 1000
    assert p.stop == pytest.approx(100.052) and not x.qualifies(120, 0.5)


def test_full_despite_debt():
    t = datetime(2021, 4, 1)
    a = Account(-200)
    b = CreditBroker(SimpleNamespace(), a)
    b.submit(Signal("T", t, "BUY", "breakout", 10, 9, 0.2, 8000, 40, 100, 0.4))
    b.on_open(t, {"T": 10})
    assert a.cash == pytest.approx(-200 - 1000 * 1.0005**2)
    assert a.equity == pytest.approx(-200 - 1000 * 1.0005 * 0.0005)
    assert a.positions["T"].shares == 100
    assert a.positions["T"].stop == pytest.approx(9.605)


@pytest.mark.parametrize("credit", [False, True])
def test_price_pool_and_ex_gates(credit):
    x, p, a = setup_fill(0)
    for op, selected, expected in [
        (99, True, "gap_down"),
        (None, True, "no_quote"),
        (101, False, "left_pool"),
    ]:
        assert execute(x, p, a, op, selected, 3, credit)[0] == expected
    x.blocked = True
    assert execute(x, p, a, 150, True, 3, credit)[0] == "ex"
    assert a.cash == 0 and x.layers == 1 and p.stop == 96


def test_effective_names():
    assert concentration([]) == (0, 0, 0)
    assert concentration([5] * 4) == (4, 0.25, 0.75)
    assert concentration([80, 20]) == pytest.approx((1 / 0.68, 0.8, 1))
