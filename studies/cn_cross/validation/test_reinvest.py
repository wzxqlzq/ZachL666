from datetime import date
from types import SimpleNamespace

import pytest

from studies.cn_cross.strategies.reinvest import Clock, START
from studies.cn_cross.validation.reinvest_stats import allocate, streaks


def d(n):
    return date(2019, 4, n)


def test_exit_clock_checks_only_on_visible_days():
    c = Clock("stock", d(1), 8, 100)
    lows = [SimpleNamespace(low_price=9)] * 20
    c.close(d(1), 9, lows)
    assert not c.signal
    c.close(d(2), 8.8, lows)
    c.sell(d(3), 1000, "hold")
    assert c.held == 1000 and c.why == "breakdown"
    assert not c.open(d(3), False)
    c.adjust(
        SimpleNamespace(rights=0, multiplier=0.5, bonus=1, transfer=0, listing=d(9))
    )
    assert c.stop == 4 and c.units == 200
    assert not c.open(d(4), True)
    assert c.open(d(9), True)
    assert c.release == d(9)


def test_same_open_releases_and_does_not_delay():
    c = Clock("stock", d(1), 8, 100)
    c.close(d(2), 8, [SimpleNamespace(low_price=9)] * 20)
    assert c.why == "fixed_stop" and c.open(d(3), True)
    c.sell(d(3), 1000, "hold")
    assert c.held == 0


@pytest.mark.parametrize("when,expected", [(START, 0), (d(9), 1000)])
def test_partial_history_start(when, expected):
    c = Clock("stock", d(1), 8, 100)
    c.sell(when, 1000, "local")
    assert c.held == expected


@pytest.mark.parametrize("rule,earlier", [("FIFO", 60), ("LIFO", 30), ("ratio", 42)])
def test_cash_allocation_conserves_total(rule, earlier):
    funds = {"a": 60, "b": 40}
    legs = allocate(funds, 70, rule)
    assert legs["a"] == earlier
    assert sum(legs.values()) == pytest.approx(70)
    assert sum(funds.values()) == pytest.approx(30)


def test_same_day_net_prevents_order_artifact():
    events = [
        dict(
            symbol="stock",
            buy="2019-04-15",
            exit="2019-05-" + str(day),
            net=v,
            contrib=v / 100,
        )
        for day, v in [(10, -5), (10, 6), (14, -3), (21, -5)]
    ]
    (run,) = streaks(events, {}, "new")
    assert run["sell_days"] == run["trades"] == 2 and run["net"] == -8
