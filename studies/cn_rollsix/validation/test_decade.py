from studies.cn_rollsix.strategies.decade import DESIGNS, BASE, exit_price, Setting
import pytest


def test_tick_and_dividend():
    assert exit_price(DESIGNS[BASE], 1, 3.42, 3.6, 0.1635, 12) == 3.48
    assert exit_price(DESIGNS["raw"], 1, 3.42, 3.6, 0.1635, 12) == 3.64
    assert exit_price(DESIGNS["high_first"], 1, 2.9, 3, 0, 3) == 3.06
    assert exit_price(DESIGNS["high_last"], 1, 2.9, 3, 0, 3) == 3.03


def test_time_and_cost():
    assert exit_price(DESIGNS["cost"], 2, 3, 4, 0.2, 59) == 3.84
    assert exit_price(DESIGNS["cost"], 2, 3, 4, 0.2, 60) == 3.80
    assert exit_price(DESIGNS["release"], 2, 3, 4, 0.2, 60) == 3.0


def test_budgets():
    for k, p in DESIGNS.items():
        assert p.core + sum(p.weights) == pytest.approx(0.2 if k == "passive20" else 1)
    with pytest.raises(ValueError):
        Setting("excess", core=0.1)
