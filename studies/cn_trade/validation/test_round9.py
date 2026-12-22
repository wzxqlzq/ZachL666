from dataclasses import replace
from types import SimpleNamespace
import pytest
from vnpy_research.config import TurtleSettings
from studies.cn_trade.strategies.round9 import Exit, PROTECT, CASES
from studies.cn_trade.validation.test_round2 import context


def model(k="P80", actions=None, slip=0):
    return Exit(TurtleSettings(), k, actions or {}, slip)


@pytest.mark.parametrize("key", CASES)
def test_existing_controls(key):
    m = model(key)
    signal = m.on_bar(replace(context(), shares=0))
    assert signal.risk == 100000 and signal.stop_distance == 4 and signal.channel == 91
    assert m.on_bar(context(1, high=145, close=60)).reason == "fixed_stop"


def test_high_is_not_close():
    m = model()
    assert m.on_bar(context(high=130, close=125)) is None
    assert m.on_bar(context(1, high=125, close=123)) is None
    assert m.on_bar(context(2, high=125, close=117)).reason == "percent_trail"


def test_profit_floor_and_reset():
    m = model()
    assert m.on_bar(context(high=130, close=130)) is None
    out = m.on_bar(context(1, high=129, close=124))
    assert out.reason == PROTECT and out.channel == 124
    assert m.on_bar(context(2, high=130, close=124)) is None


def test_same_day_and_priority():
    assert model().on_bar(context(high=140, close=130)).reason == PROTECT
    assert model().on_bar(context(high=150, close=130)).reason == "percent_trail"
    assert model("F10").on_bar(context(high=140, close=130)) is None
    assert model(slip=5).on_bar(context(high=140, close=130)) is None


def test_previous_high_and_ex():
    sym = "000001.SZSE"
    m = model(
        actions={sym: [SimpleNamespace(ex=context(1).closed_at.date(), multiplier=0.5)]}
    )
    assert m.on_bar(context(high=140, close=129)) is None
    assert m.on_bar(context(2, high=65, entry=60, close=65, stop=30)).channel == 66


def test_f10_catches_up():
    m = model()
    assert m.on_bar(context(high=150, close=150)) is None
    assert m.on_bar(context(1, high=220, close=210)) is None
    sig = m.on_bar(context(2, high=212, close=198))
    assert sig.reason == "percent_trail" and sig.channel == 198
