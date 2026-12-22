from types import SimpleNamespace
import pytest
from studies.atr_profit.strategies.profit import (
    floor_net,
    scale_order,
    layer_check,
    distribute_sale,
)


def test_example():
    assert scale_order(1, 1) * 1e5 == scale_order(2, 1) * 1e5 / 2 == 500
    assert floor_net(10, 1000, 11, 500, 9.5) == -1250
    assert floor_net(10, 1000, 11, 500, 10.75) == 625
    assert floor_net(10, 1000, 11, 500, 10 + 1 / 3) == pytest.approx(0)
    assert floor_net(10, 1000, 11, 500, 10 + 1 / 3, 25) == pytest.approx(-25)


def test_layer_and_lifo():
    base = SimpleNamespace(qty=1000, stop=9.5, net=-10000)
    addon = SimpleNamespace(qty=500, stop=10.75, net=-5500)
    t = SimpleNamespace(layers=[base, addon], high=11, trail=0, draw=0.12)
    assert layer_check(t, 11, 10.75, None, True, False) == ([1], "layer")
    assert layer_check(t, 11, 9.3, None, True, False) == ([0, 1], "stop")
    distribute_sale(t.layers, 600, 10.6, 6)
    assert addon.qty == 0 and base.qty == 900 and addon.net == -205
    assert base.net + addon.net == pytest.approx(-15500 + 600 * 10.6 - 6)
    assert layer_check(t, 11, 10.1, None, True, False) == ([], "")


def test_full_overrides_layer():
    tr = SimpleNamespace(
        layers=[SimpleNamespace(qty=40, stop=9), SimpleNamespace(qty=20, stop=10.5)],
        high=12,
        trail=0,
        draw=0.12,
    )
    assert layer_check(tr, 12, 10.45, None, True, False) == ([0, 1], "trail")


def test_cost_and_coverage():
    from studies.atr_profit.strategies.profit import cost_floor, covered_lots

    assert cost_floor(1500, -15500, lambda p: 0) == 10.34
    assert cost_floor(1500, -15500, lambda p: 30) == 10.36
    assert covered_lots(500, lambda n: n // 100 * 100, lambda n: 129 - 0.5 * n) == 200
    assert covered_lots(500, lambda n: n // 100 * 100, lambda n: -1 - 0.5 * n) == 0
