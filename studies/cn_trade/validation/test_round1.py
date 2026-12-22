"""Small signal fixtures for the fixed cap80 comparison."""

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

from studies.cn_trade.strategies.round1 import CASES, Rules
from vnpy_research.config import TurtleSettings
from vnpy_research.strategies import Context


def example():
    end = datetime(2025, 1, 10, 15)

    def bar(n, price):
        return SimpleNamespace(
            datetime=end - timedelta(days=n),
            vt_symbol="000001.SZSE",
            close_price=price,
            high_price=price + 0.5,
            low_price=price - 0.5,
        )

    daily = [bar(i, 10 if i > 20 else 12) for i in range(60, 0, -1)]
    daily[-38].high_price = 16
    return Context(bar(0, 13), end, daily, 1_000_000, 100)


def test_entries_and_risk():
    c = example()
    # 13 breaks the short channel only. Today's high must not enter the channel.
    for k, (entry, exit_) in CASES.items():
        signal = Rules(TurtleSettings(), entry, exit_).on_bar(c)
        if k in ("T0", "T1", "T6", "T7"):
            assert signal is None
        else:
            assert signal.reason in {"breakout", "ma_bullish", "eligible"}
            assert signal.risk == 10000 and signal.stop_distance == 2 * signal.atr
            assert (
                signal.requested == int(signal.risk / signal.stop_distance / 100) * 100
            )


def test_pullback_requires_touch_and_reclaim():
    c = example()
    model = Rules(TurtleSettings(), "pullback", "low20")
    c.bar.low_price = 12
    assert model.on_bar(c).reason == "pullback"
    c.bar.close_price = 12
    assert model.on_bar(c) is None
    c.bar.close_price = 13
    c.daily[0].close_price = 500
    assert model.on_bar(c) is None


def test_every_account_prioritizes_the_fixed_stop():
    c = replace(example(), shares=100, stop=13)
    for pair in CASES.values():
        signal = Rules(TurtleSettings(), *pair).on_bar(c)
        assert (signal.reason, signal.side, signal.requested) == (
            "fixed_stop",
            "SELL",
            100,
        )


def test_exit_conditions_are_independent():
    c = replace(example(), shares=100, stop=5)
    c.bar.close_price = 11
    for entry, exit_ in CASES.values():
        signal = Rules(TurtleSettings(), entry, exit_).on_bar(c)
        if exit_ == "ma":
            assert signal is None
        else:
            assert signal.reason == "breakdown"
    c.bar.close_price = 13
    for b in c.daily[-10:]:
        b.close_price = 9
    for entry, exit_ in CASES.values():
        signal = Rules(TurtleSettings(), entry, exit_).on_bar(c)
        if exit_ == "ma":
            assert signal.reason == "ma_bearish"
        else:
            assert signal is None
