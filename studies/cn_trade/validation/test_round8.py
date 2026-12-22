from types import SimpleNamespace
from dataclasses import replace
import pytest
from vnpy_research.config import TurtleSettings
from studies.cn_trade.strategies.round8 import Exit, CASES
from studies.cn_trade.validation.test_round2 import context


def model(k="C10", actions=None, slip=0):
    return Exit(TurtleSettings(), k, actions or {}, slip)


@pytest.mark.parametrize("k", CASES)
def test_controls(k):
    m = model(k)
    buy = m.on_bar(replace(context(), shares=0))
    assert buy.channel == 91 and buy.risk == 100000 and buy.stop_distance == 4
    assert m.on_bar(context(1, high=140, close=60)).reason == "fixed_stop"


def test_spike_is_not_confirmation():
    bar = context(high=124, close=105)
    assert model("H10").on_bar(bar).reason == "percent_trail"
    m = model()
    assert m.on_bar(bar) is None
    assert m.on_bar(context(1, high=112, close=88)).reason == "breakdown"


def test_preconfirmation_peak_equality_and_reset():
    m = model()
    assert m.on_bar(context(high=125, close=105)) is None
    out = m.on_bar(context(1, high=113, close=110))
    assert out.reason == "percent_trail" and out.channel == 112.5
    assert m.on_bar(context(3, high=106, close=91)) is None


def test_slippage_and_switch_stays_active():
    m = model(slip=5)
    assert m.on_bar(context(high=120, close=110)) is None
    assert not m.armed
    assert m.on_bar(context(1, high=112, close=110.06)) is None
    assert m.on_bar(context(2, high=109, close=108)).channel == 108


def test_ex_before_and_after_confirmation():
    sym = "000001.SZSE"
    a = SimpleNamespace(ex=context(1).closed_at.date(), multiplier=0.5)
    for close in (109, 116):
        m = model(actions={sym: [a]})
        assert m.on_bar(context(high=124, close=close)) is None
        assert m.on_bar(
            context(3, entry=55, high=55, close=55, stop=30)
        ).channel == pytest.approx(55.8)
