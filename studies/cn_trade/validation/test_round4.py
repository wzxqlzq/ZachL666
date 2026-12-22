from dataclasses import replace
from types import SimpleNamespace
import pytest
from studies.cn_trade.strategies.round4 import CASES, Exit
from studies.cn_trade.validation.test_round2 import context
from vnpy_research.config import TurtleSettings


def model(k, events=None):
    return Exit(TurtleSettings(), k, events or {}, 0)


@pytest.mark.parametrize("key", CASES)
def test_unchanged_risk(key):
    m = model(key)
    b = m.on_bar(replace(context(), shares=0))
    assert (
        b.channel == 91
        and b.risk == 100000
        and b.stop_distance == 4
        and b.requested == 25000
    )
    assert m.on_bar(context(1, high=175, close=59)).reason == "fixed_stop"


@pytest.mark.parametrize(
    "key,hi,expected",
    [
        ("W15", 110, 93.5),
        ("W20", 110, 88),
        ("T20", 125, 110),
        ("G3C", 125, 102.5),
        ("T40", 135, 110.7),
        ("G3C", 135, 118.8),
    ],
)
def test_one_change(key, hi, expected):
    s = model(key).on_bar(context(high=hi, close=85))
    assert s.channel == pytest.approx(expected)


def test_volatility_switch_and_floor():
    a, b = model("G3C"), model("V3")
    for m in (a, b):
        assert m.on_bar(context(high=159, close=155)) is None
        assert m.trails["000001.SZSE"].floor == pytest.approx(159 * 0.88)
    assert a.on_bar(context(1, high=160, close=152)) is None
    assert b.on_bar(context(1, high=160, close=152)).channel == 154
    assert b.on_bar(context(2, high=110, close=102)) is None
    assert b.final_stage["000001.SZSE"] is None
    m = model("V3")
    assert m.on_bar(context(high=160, close=156)) is None
    assert m.on_bar(context(1, high=160, close=154, spread=4)).channel == 154


def test_rebased_atr_floor_over_gap():
    a = SimpleNamespace(ex=context(1).closed_at.date(), multiplier=0.5)
    m = model("V3", {"000001.SZSE": [a]})
    assert m.on_bar(context(high=160, close=156)) is None
    assert m.on_bar(context(3, high=80, entry=78, close=76, spread=3)).channel == 77
