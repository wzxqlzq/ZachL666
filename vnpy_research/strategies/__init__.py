"""Time- and execution-independent signal generation."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from math import floor
from typing import Protocol

from vnpy.trader.object import BarData
from ..config import DualMASettings, TradingSettings, TurtleSettings


@dataclass(frozen=True)
class Signal:
    symbol: str
    time: datetime
    side: str
    reason: str
    price: float
    channel: float
    atr: float
    equity: float
    risk: float
    requested: int
    stop_distance: float


@dataclass(frozen=True)
class Context:
    bar: BarData
    closed_at: datetime
    daily: Sequence[BarData]
    equity: float
    lot: int
    shares: int = 0
    stop: float = 0


class Strategy(Protocol):
    def on_bar(self, context: Context) -> Signal | None: ...


class AtrLong:
    """Both built-ins use ATR sizing. Other strategies need only implement on_bar."""

    cfg: TradingSettings

    def trigger(
        self, daily: list[BarData], context: Context
    ) -> tuple[str, float] | None:
        raise NotImplementedError

    def on_bar(self, context: Context) -> Signal | None:
        c = context
        cfg = self.cfg
        daily = [b for b in c.daily if b.datetime.date() < c.closed_at.date()]
        if len(daily) < cfg.history:
            return None
        event = (
            ("fixed_stop", c.stop)
            if c.shares and c.bar.close_price <= c.stop
            else self.trigger(daily, c)
        )
        if not event:
            return None
        return self.signal(c, event, self.atr(daily))

    def atr(self, daily: list[BarData]) -> float:
        cfg = self.cfg
        tr = [
            max(
                b.high_price - b.low_price,
                abs(b.high_price - a.close_price),
                abs(b.low_price - a.close_price),
            )
            for a, b in zip(
                daily[-cfg.atr_window - 1 : -1], daily[-cfg.atr_window :], strict=True
            )
        ]
        return sum(tr) / cfg.atr_window

    def signal(self, c: Context, event: tuple[str, float], atr: float) -> Signal | None:
        cfg = self.cfg
        reason, threshold = event
        price = c.bar.close_price
        if c.shares:
            return Signal(
                c.bar.vt_symbol,
                c.closed_at,
                "SELL",
                reason,
                price,
                threshold,
                atr,
                c.equity,
                0,
                c.shares,
                0,
            )
        if atr <= 0:
            return None
        budget = c.equity * cfg.risk_per_trade
        distance = atr * cfg.stop_atr_multiple
        volume = floor(budget / distance / c.lot) * c.lot
        return Signal(
            c.bar.vt_symbol,
            c.closed_at,
            "BUY",
            reason,
            price,
            threshold,
            atr,
            c.equity,
            budget,
            volume,
            distance,
        )


class Turtle(AtrLong):
    cfg: TurtleSettings

    def __init__(self, settings: TurtleSettings) -> None:
        self.cfg = settings

    def trigger(
        self, daily: list[BarData], context: Context
    ) -> tuple[str, float] | None:
        price = context.bar.close_price
        if context.shares:
            low = min(b.low_price for b in daily[-self.cfg.exit_window :])
            return ("breakdown", low) if price < low else None
        high = max(b.high_price for b in daily[-self.cfg.entry_window :])
        return ("breakout", high) if price > high else None


class DualMA(AtrLong):
    """Enter an uptrend on bar confirmation; exit on a bearish daily regime."""

    cfg: DualMASettings

    def __init__(self, settings: DualMASettings) -> None:
        self.cfg = settings

    def trigger(
        self, daily: list[BarData], context: Context
    ) -> tuple[str, float] | None:
        closes = [b.close_price for b in daily[-self.cfg.slow :]]
        fast = sum(closes[-self.cfg.fast :]) / self.cfg.fast
        slow = sum(closes) / self.cfg.slow
        if context.shares:
            return ("ma_bearish", slow) if fast < slow else None
        return ("ma_bullish", fast) if context.bar.close_price > fast > slow else None


def make_strategy(settings: TradingSettings) -> Strategy:
    return (
        Turtle(settings) if isinstance(settings, TurtleSettings) else DualMA(settings)
    )
