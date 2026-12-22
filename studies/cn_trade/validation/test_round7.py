from dataclasses import replace
from types import SimpleNamespace
import pytest
from vnpy_research.config import TurtleSettings
from studies.cn_trade.validation.test_round2 import context
from studies.cn_trade.strategies.round7 import Exit, FAIL


def started(key="S0E", actions=()):
    model = Exit(TurtleSettings(), key, {"000001.SZSE": actions}, 5)
    buy = model.on_bar(replace(context(), shares=0))
    assert buy.channel == 91 and buy.stop_distance == 4
    return model


@pytest.mark.parametrize("case", ["S0E", "F10E"])
def test_fifth_effective_bar_inclusive_and_equality(case):
    m = started(case)
    for i in (1, 2, 7, 8):
        assert m.on_bar(context(i, high=96, close=91)) is None
    assert m.on_bar(context(10, high=96, close=90.9)).reason == FAIL


@pytest.mark.parametrize("case", ["S0", "F10"])
def test_unmodified(case):
    assert started(case).on_bar(context(1, high=94, close=90)) is None
    m = started(case + "E")
    for i in range(1, 6):
        assert m.on_bar(context(i, high=94, close=92)) is None
    assert m.on_bar(context(6, high=94, close=90)) is None


def test_precedence():
    assert started().on_bar(context(1, close=60)).reason == "fixed_stop"
    assert started().on_bar(context(1, close=88)).reason == "breakdown"
    assert started("F10E").on_bar(context(1, close=90)).reason == "percent_trail"


def test_rebase_and_reset():
    a = SimpleNamespace(ex=context(1).closed_at.date(), multiplier=0.99)
    m = started(actions=(a,))
    assert m.on_bar(context(2, close=90.5)) is None
    assert m.on_bar(context(3, close=90)).channel == pytest.approx(90.09)
    assert m.on_bar(replace(context(4, spread=2), shares=0)).channel == 92
    assert m.on_bar(context(5, close=91.5)).reason == FAIL
