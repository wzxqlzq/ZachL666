"""Point-in-time selection schedules shared by otherwise independent portfolios."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from vnpy.trader.object import BarData

from ..config import (
    FixedSettings,
    MomentumSettings,
    PortfolioConfig,
    SelectionSettings,
    TrendSettings,
)
from ..data import History

Bars = Mapping[str, Sequence[BarData]]


class Selector(Protocol):
    def select(self, as_of: date, daily: Bars) -> tuple[str, ...]: ...


class FixedPool:
    def __init__(self, symbols: Iterable[str]) -> None:
        self.symbols = tuple(sorted(symbols))

    def select(self, as_of: date, daily: Bars | None = None) -> tuple[str, ...]:
        return (
            self.symbols
            if daily is None
            else tuple(s for s in self.symbols if s in daily)
        )


class Momentum:
    def __init__(self, settings: MomentumSettings) -> None:
        self.cfg = settings

    def select(self, as_of: date, daily: Bars) -> tuple[str, ...]:
        scores = []
        for symbol, bars in daily.items():
            if len(bars) < self.cfg.history or bars[-1].datetime.date() != as_of:
                continue
            change = bars[-1].close_price / bars[-self.cfg.history].close_price - 1
            scores.append((-change, symbol))
        return tuple(symbol for _, symbol in sorted(scores)[: self.cfg.top_n])


class Trend:
    def __init__(self, settings: TrendSettings) -> None:
        self.cfg = settings

    def select(self, as_of: date, daily: Bars) -> tuple[str, ...]:
        selected = []
        for symbol, bars in daily.items():
            if len(bars) < self.cfg.slow or bars[-1].datetime.date() != as_of:
                continue
            closes = [b.close_price for b in bars[-self.cfg.slow :]]
            fast = sum(closes[-self.cfg.fast :]) / self.cfg.fast
            if closes[-1] > fast > sum(closes) / self.cfg.slow:
                selected.append(symbol)
        return tuple(sorted(selected))


@dataclass(frozen=True)
class Selection:
    effective: date
    as_of: date
    symbols: tuple[str, ...]


def build_schedule(
    settings: SelectionSettings,
    history: History,
    selector: Selector | None = None,
    market: PortfolioConfig | None = None,
) -> dict[date, Selection]:
    """At local open a selector receives only completed bars through last session."""
    if selector is None:
        if isinstance(settings, FixedSettings):
            selector = FixedPool(history.daily)
        elif isinstance(settings, MomentumSettings):
            selector = Momentum(settings)
        else:
            selector = Trend(settings)
    start = min(history.sessions)
    past = {
        s: [b for d, b in sorted(days.items()) if d < start]
        for s, days in history.daily.items()
    }
    previous = max(b.datetime.date() for bars in past.values() for b in bars)
    schedule: dict[date, Selection] = {}
    selected: tuple[str, ...] = ()
    for day in sorted(history.sessions):
        eligible = (
            set(market.eligible(day)) if market and market.membership else past.keys()
        )
        if (
            not schedule
            or settings.frequency == "daily"
            or day.isocalendar()[:2] != previous.isocalendar()[:2]
        ):
            # Keep a stable snapshot, including symbols outside yesterday's shortlist.
            window = {
                s: tuple(bars[-settings.history :]) if settings.history else ()
                for s, bars in past.items()
                if s in eligible
            }
            selected = selector.select(previous, window)
            if (
                len(set(selected)) != len(selected)
                or not set(selected) <= window.keys()
            ):
                raise ValueError("Selector returned duplicate or unknown symbols")
            schedule[day] = Selection(day, previous, selected)
        elif not set(selected) <= eligible:
            # Exclusions take effect even between weekly rankings.
            selected = tuple(s for s in selected if s in eligible)
            schedule[day] = Selection(day, previous, selected)
        for s, days in history.daily.items():
            if day in days:
                past[s].append(days[day])
        previous = day
    return schedule
