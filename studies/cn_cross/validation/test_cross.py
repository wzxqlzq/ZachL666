"""Regression tests for the two-factor comparison and the independent audit."""

from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

from studies.cn_cross.strategies.exit import TenPercent
from studies.cn_cross.validation import audit, metrics


def observation(day, high, close, stop=50):
    return SimpleNamespace(
        closed_at=day,
        equity=10000000,
        bar=SimpleNamespace(vt_symbol="x", high_price=high, close_price=close),
        shares=100,
        daily=[],
        stop=stop,
    )


def test_high_water_mark_moves_with_split():
    day = datetime(2022, 1, 5)
    split = SimpleNamespace(ex=day.date() + timedelta(1), multiplier=0.5)
    strategy = TenPercent(None, {"x": [split]})
    assert strategy.trigger([], observation(day, 120, 116)) is None
    assert strategy.trigger([], observation(day + timedelta(1), 58, 55)) is None
    assert strategy.trigger([], observation(day + timedelta(2), 55, 54)) == (
        "percent_trail",
        54.0,
    )


def test_fixed_stop_is_checked_first():
    day = datetime(2022, 1, 5)
    strategy = TenPercent(SimpleNamespace(history=0, atr_window=1), {})
    context = observation(day, 110, 90, 95)
    strategy.atr = lambda history: 5.0
    signal = strategy.on_bar(context)
    assert signal.reason == "fixed_stop"
    assert signal.channel == 95


def test_sell_open_includes_entitlements_excludes_intraday_high():
    dates = [str(date(2020, 1, 1) + timedelta(i)) for i in range(59)]
    raw = np.zeros((1, len(dates), 5))
    raw[:] = [99, 100, 98, 99, 1]
    raw[0, 55] = [99, 102, 99, 101, 1]
    raw[0, 56] = [100, 102, 98, 101, 1]
    raw[0, 57] = [100, 101, 95, 95, 1]
    raw[0, 58] = [47, 200, 45, 50, 1]
    fill = 100 * 1.0005
    profit = 200 * 47 * 0.9995 * 0.9995 + 100 - 100 * fill * 1.0005
    data = {
        "orders.csv": [
            dict(
                symbol="x",
                side=side,
                signal_time=dates[i],
                time=dates[i + 1],
                filled=q,
                status="FILLED",
                fill_price=p,
                commission=q * p * 0.0005,
                stop=fill - 4,
            )
            for side, i, q, p in [
                ("BUY", 55, 100, fill),
                ("SELL", 57, 200, 47 * 0.9995),
            ]
        ],
        "signals.csv": [
            dict(
                symbol="x",
                side="BUY",
                time=dates[55],
                equity=40000,
                price=101,
                channel=100,
                stop_distance=4,
                risk=400,
                requested=100,
            ),
            dict(
                symbol="x",
                side="SELL",
                time=dates[57],
                equity=40000,
                price=95,
                channel=fill - 4,
            ),
        ],
        "equity_curve.csv": [dict(time=d, equity=40000) for d in dates],
        "entitlements.csv": [
            dict(kind="ex", symbol="x", day=dates[58], dividend=100, shares_added=100)
        ],
        "trades.csv": [
            dict(
                symbol="x",
                entry_time=dates[56],
                exit_time=dates[58],
                entry_price=fill,
                entry_shares=100,
                net_pnl=profit,
                exit_reason="fixed_stop",
                shares=200,
                rights_cost=0,
                dividends=100,
                last_price=47 * 0.9995,
                return_pct=profit / (fill * 100 * 1.0005) * 100,
            )
        ],
    }
    with patch.object(audit, "read", side_effect=lambda path: data[path.name]):
        result = audit.verify_book(
            Path("."), "D", dict(days=dates, symbols=["x"]), raw, {"x": {58: 0.5}}
        )
    assert result[0]["peak_close"] == pytest.approx(101 / fill - 1)
    assert result[0]["peak_profit"] == pytest.approx(
        102 * 100 * 0.9995**2 - 100 * fill * 1.0005
    )


def test_period_opening_participates_in_drawdown():
    levels = np.array([100.0, 75.0, 90.0, 110.0])
    stat = metrics.performance(levels, np.diff(levels) / levels[:-1])
    assert stat["drawdown"] == -0.25


def test_paired_samples_of_identical_paths():
    x = np.tile(np.linspace(-0.02, 0.021, 227)[:, None], (1, 4))
    with patch.object(metrics, "DRAWS", 90):
        rows = metrics.interval(x, "test", 60)
    for row in rows:
        assert abs(row["delta"]) < 1e-10
        assert abs(row["low"]) + abs(row["high"]) < 1e-10
