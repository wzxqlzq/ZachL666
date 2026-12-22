from types import SimpleNamespace
import pytest
from studies.cn_trade.strategies.round10 import Stack, execute
from studies.cn_trade.strategies.round2 import ExitRule
from studies.cn_trade.validation.test_round2 import context
from vnpy_research.config import TurtleSettings


def setup_fill(cash=1e6):
    return (
        Stack(None, 2, 1000, 100, 100),
        SimpleNamespace(
            entry_price=100, entry_shares=100, shares=100, stop=96, entry_fee=5
        ),
        SimpleNamespace(cash=cash),
    )


@pytest.mark.parametrize("raise_stop", [False, True])
def test_partial_first_cap_and_gate(raise_stop):
    x, p, a = setup_fill()
    assert not x.qualifies(100.999, 0.5) and x.qualifies(101, 0.5)
    status, q, px, fee = execute(x, p, a, 100, True, raise_stop)
    assert status == "full" and q == 1000 and x.layers == 2 and p.shares == 1100
    assert px == pytest.approx(100.05) and p.stop == pytest.approx(
        96.05 if raise_stop else 96
    )
    assert p.entry_price * 1100 == pytest.approx(100 * 100 + px * 1000)
    assert p.entry_fee == pytest.approx(5 + fee)
    assert x.last == px and not x.qualifies(101, 0.5)


def test_no_skipping_and_four_layer_limit():
    x, p, a = setup_fill()
    for i in range(3):
        assert x.qualifies(170, 0.5)
        assert execute(x, p, a, 110 + i, True, True)[1] == 1000
        assert x.layers == 2 + i
    assert not x.qualifies(1000, 0.5)


def test_zero_and_cash_partial():
    x, p, a = setup_fill(9999)
    assert execute(x, p, a, 100, True, True)[0] == "no_cash" and x.layers == 1
    a.cash = 12000
    assert execute(x, p, a, 100, True, True)[:2] == ("partial", 100)
    assert x.layers == 2 and x.cap == 1000


@pytest.mark.parametrize(
    "op,in_pool,blocked,reason",
    [
        (None, True, False, "no_quote"),
        (110, False, False, "left_pool"),
        (110, True, True, "ex"),
        (99, True, False, "gap_down"),
    ],
)
def test_veto(op, in_pool, blocked, reason):
    x, p, a = setup_fill()
    x.blocked = blocked
    assert execute(x, p, a, op, in_pool, True)[0] == reason
    assert a.cash == 1e6 and p.shares == 100 and x.layers == 1
    assert x.qualifies(110, 0.5) == (not blocked)


def test_high_not_reset_and_stop_first():
    m = ExitRule(TurtleSettings(), "S5", {}, 5)
    assert m.on_bar(context(0, high=130, close=125)) is None
    assert m.on_bar(context(1, high=121, entry=120, close=117)).channel == 117
    assert m.on_bar(context(2, high=135, close=114, stop=115)).reason == "fixed_stop"
