from dataclasses import replace
from types import SimpleNamespace

import pytest

from studies.cn_trade.strategies.round3 import CASES, Exit
from studies.cn_trade.validation.test_round2 import context
from vnpy_research.config import TurtleSettings


def model(key, events=None, slippage=5):
    return Exit(TurtleSettings(), key, events or {}, slippage)


@pytest.mark.parametrize("key", CASES)
def test_controls_unchanged(key):
    m = model(key)
    s = m.on_bar(replace(context(), shares=0))
    assert s.reason == "breakout" and s.channel == 91 and s.risk == 100000
    assert s.stop_distance == 4 and s.requested == 25000
    assert m.on_bar(context(1, high=170, close=60)).reason == "fixed_stop"


@pytest.mark.parametrize("key", ["A20_10", "H20"])
def test_activation_uses_fill_high_same_day_and_resets(key):
    m = model(key)
    assert m.on_bar(context(high=120, close=100)) is None
    signal = m.on_bar(context(1, high=121, close=108))
    assert signal.reason == "percent_trail"
    assert signal.channel == pytest.approx(108.9)
    assert m.on_bar(context(3, high=101, close=94)) is None
    assert m.activation["000001.SZSE"] is None


def test_switch_vs_wait_and_fixed():
    day = context(high=105, close=88)
    assert model("H10").on_bar(day).reason == "breakdown"
    assert model("F10").on_bar(day).reason == "percent_trail"
    assert model("A10_10").on_bar(day) is None
    m = model("H10")
    assert m.on_bar(context(high=112, close=108)) is None
    assert m.on_bar(context(1, high=105, close=88)).reason == "percent_trail"


def test_event_rebases_both_cost_and_running_high():
    a = SimpleNamespace(ex=context(1).closed_at.date(), multiplier=0.5)
    for rise, expected in [(116, 55.8), (130, 58.5)]:
        m = model("A20_10", {"000001.SZSE": [a]})
        assert m.on_bar(context(high=rise, close=rise - 1)) is None
        signal = m.on_bar(context(2, entry=58, high=62, close=55, stop=30))
        assert signal.channel == pytest.approx(expected)


def test_ratcheting_and_equality():
    m = model("A20_10", slippage=0)
    assert m.on_bar(context(high=120, close=115)) is None
    assert m.on_bar(context(1, high=114, close=108)).channel == 108
    m = model("G3C")
    for i, (high, close, expected) in enumerate(
        [(110, 104, 90.2), (140, 134, 123.2), (165, 158, 151.8)]
    ):
        assert m.on_bar(context(i, high=high, close=close)) is None
        assert m.trails["000001.SZSE"].floor == pytest.approx(expected)
    assert m.on_bar(context(3, high=155, close=150)).reason == "tiered_trail"
