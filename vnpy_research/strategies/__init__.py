"""Time- and execution-independent signal generation."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from math import floor
from typing import Protocol

from vnpy.trader.object import BarData
from ..config import TurtleSettings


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


class Turtle:
    def __init__(self, settings: TurtleSettings) -> None:
        self.cfg = settings

    def on_bar(self, context: Context) -> Signal | None:
        c = context
        cfg = self.cfg
        daily = [b for b in c.daily if b.datetime.date() < c.closed_at.date()]
        if len(daily) < cfg.history:
            return None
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
        atr = sum(tr) / cfg.atr_window
        price = c.bar.close_price
        if c.shares:
            low = min(b.low_price for b in daily[-cfg.exit_window :])
            if price < low or price <= c.stop:
                reason = "fixed_stop" if price <= c.stop else "breakdown"
                return Signal(
                    c.bar.vt_symbol,
                    c.closed_at,
                    "SELL",
                    reason,
                    price,
                    c.stop if reason == "fixed_stop" else low,
                    atr,
                    c.equity,
                    0,
                    c.shares,
                    0,
                )
            return None
        high = max(b.high_price for b in daily[-cfg.entry_window :])
        if price <= high or atr <= 0:
            return None
        budget = c.equity * cfg.risk_per_trade
        distance = atr * cfg.stop_atr_multiple
        volume = floor(budget / distance / c.lot) * c.lot
        return Signal(
            c.bar.vt_symbol,
            c.closed_at,
            "BUY",
            "breakout",
            price,
            high,
            atr,
            c.equity,
            budget,
            volume,
            distance,
        )
