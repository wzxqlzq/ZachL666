from dataclasses import replace
from datetime import date
from types import SimpleNamespace
import numpy as np
import pytest

from studies.cn_trade.experiments.profile_round6 import scales
from studies.cn_trade.strategies.round6 import width, Exit, NAMES, PAIRS
from studies.cn_trade.validation.test_round2 import context
from studies.cn_trade.validation.round6 import decompose
from vnpy_research.config import TurtleSettings


@pytest.mark.parametrize("r", [0.5, 1, 2, 4])
def test_symmetric(r):
    x = [r, r, r, 1, 1, 1]
    for a, b in PAIRS:
        assert width(a, x) == pytest.approx(0.1 * r)
        assert width(b, x) == pytest.approx(0.1 / r)
        assert width(a, x) * width(b, x) == pytest.approx(0.01)
    assert width("B", x) == 0.1


@pytest.mark.parametrize("v", [0.0, np.nan])
def test_safe_cold_start(v):
    for x in [[v, v, v, 1, 1, 1], [1, 1, 1, v, v, v]]:
        for k in NAMES:
            assert width(k, x) == 0.1


def test_volatility_signs():
    x = np.array([0.0, 0.02, -0.01, 0.0])
    std, up, down = scales(x)
    assert std == pytest.approx(x.std(ddof=1))
    assert up == pytest.approx(0.01)
    assert down == pytest.approx(0.005)
    assert width("SW", [0.02, 0, 0.005, 0.01, 0, 0.01]) == 0.2
    assert width("DW", [0.02, 0, 0.005, 0.01, 0, 0.01]) == 0.05


@pytest.mark.parametrize("k", NAMES)
def test_entry_and_fixed_stop_priority(k):
    m = Exit(TurtleSettings(), k, {}, 5, None)
    order = m.on_bar(replace(context(), shares=0))
    assert order.channel == 91 and order.risk == 100000 and order.stop_distance == 4
    assert order.requested == 25000
    assert m.on_bar(context(1, high=150, close=59)).reason == "fixed_stop"


def test_old_floor_survives_high_vol_and_cash_action():
    d = date(2020, 1, 2)
    p = SimpleNamespace(gap=lambda k, t, s: 0.1 if t < d else 1.2)
    x = Exit(
        TurtleSettings(),
        "SW",
        {"000001.SZSE": [SimpleNamespace(ex=d, multiplier=0.5)]},
        5,
        p,
    )
    assert x.on_bar(context(high=110, close=108)) is None
    assert x.on_bar(context(3, high=56, close=49.5, entry=52, stop=40)).channel == 49.5
    assert x.on_bar(context(4, high=55, close=46, entry=52, stop=40)) is None


def test_cash_bridge():
    def trade(s, n):
        return dict(symbol=s, entry="2021-01-01", exit="2022-01-01", net=n)

    x = decompose(
        [trade("a", 3), trade("b", -2)],
        [trade("a", 5), trade("b", -3)],
        [trade("a", 8), trade("c", -6)],
        "all",
    )
    assert (
        x["exit_effect"] == 1
        and x["size"] == 3
        and x["added"] == -6
        and x["foregone"] == 3
    )
    assert x["delta"] == 1
