from dataclasses import replace
from types import SimpleNamespace
import numpy as np
import pytest
from vnpy_research.config import TurtleSettings
from studies.cn_trade.strategies.round5 import lagged, width, NAMES, Exit
from studies.cn_trade.validation.test_round2 import context


def sample():
    close = np.linspace(90.0, 103.0, 80) + np.sin(np.arange(80))
    raw = np.column_stack((close, close + 1, close - 1, close, np.ones(80)))
    return raw


def test_future_prices_not_used():
    r = sample()
    days = np.arange(78)
    actual = lagged(r, np.ones(80), days)
    r[60:, 1:4] *= 1.7
    changed = lagged(r, np.ones(80), days)
    np.testing.assert_equal(actual[:61], changed[:61])
    assert not np.allclose(actual[61], changed[61])


def test_rebase_and_skip_suspension():
    r = sample()
    r[35] = 0.0
    days = np.arange(80)
    expected = lagged(r, np.ones(80), days)
    assert np.isnan(expected[20]).all()
    np.testing.assert_equal(expected[35], expected[36])
    r[35:, :4] *= 0.5
    f = np.ones(80)
    f[35] = 0.5
    np.testing.assert_allclose(lagged(r, f, days), expected)


def test_scale_and_denominator():
    v = np.array([0.01, 0.02, 0.04, 0.005])
    assert width("V6", v, v) == pytest.approx(0.1)
    for k in ("V2", "V3", "V4", "V5"):
        assert width(k, v, v * 2) == pytest.approx(0.05)
        assert width(k, v, np.zeros(4)) == 0.1


@pytest.mark.parametrize("k", NAMES)
def test_frozen_entry_and_initial_stop(k):
    m = Exit(TurtleSettings(), k, {}, 5, None)
    b = m.on_bar(replace(context(), shares=0))
    assert (
        b.channel == 91
        and b.requested == 25000
        and b.risk == 100000
        and b.stop_distance == 4
    )
    assert m.on_bar(context(1, high=120, close=60)).reason == "fixed_stop"


def test_line_tightens_and_never_retreats():
    widths = iter([0.2, 0.1, 0.25, 0.25])
    m = Exit(
        TurtleSettings(), "V3", {}, 5, SimpleNamespace(gap=lambda *args: next(widths))
    )
    assert m.on_bar(context(high=110, close=101)) is None
    assert m.on_bar(context(1, high=108, close=101)) is None
    assert m.on_bar(context(2, high=109, close=99)).channel == 99
    assert m.on_bar(context(3, high=101, close=94)) is None
