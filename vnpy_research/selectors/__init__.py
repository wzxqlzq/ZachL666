"""Point-in-time selection schedules shared by otherwise independent portfolios."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from vnpy.trader.object import BarData

from ..config import (
    FixedSettings,
    PortfolioConfig,
    RankSettings,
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


class Ranked:
    def __init__(self, settings: RankSettings) -> None:
        self.cfg = settings

    def score(self, bars: Sequence[BarData]) -> float:
        """Larger is better. The last observation is the previous session."""
        window = bars[-self.cfg.history :]
        if self.cfg.name == "near_high":
            return window[-1].close_price / max(bar.high_price for bar in window)
        if self.cfg.name == "low_volatility":
            returns = [
                b.close_price / a.close_price - 1
                for a, b in zip(window, window[1:], strict=False)
            ]
            mean = sum(returns) / len(returns)
            # Negative variance gives the same order as ascending volatility.
            return -sum((r - mean) ** 2 for r in returns) / len(returns)
        if self.cfg.name == "momentum":
            return window[-1].close_price / window[0].close_price - 1
        raise ValueError(f"Unknown ranking: {self.cfg.name}")

    def select(self, as_of: date, daily: Bars) -> tuple[str, ...]:
        scores = []
        for symbol, bars in daily.items():
            if len(bars) < self.cfg.history or bars[-1].datetime.date() != as_of:
                continue
            scores.append((-self.score(bars), symbol))
        return tuple(symbol for _, symbol in sorted(scores)[: self.cfg.top_n])


# Backwards compatible with callers that constructed the momentum selector directly.
Momentum = Ranked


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
            slow = sum(closes) / self.cfg.slow
            if closes[-1] > fast > slow:
                selected.append((-(fast / slow) if self.cfg.top_n else 0, symbol))
        return tuple(s for _, s in sorted(selected)[: self.cfg.top_n])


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
        elif isinstance(settings, RankSettings):
            selector = Ranked(settings)
        else:
            selector = Trend(settings)
    size = max(1, settings.history)
    past = history.completed(size)
    previous = max(b.datetime.date() for bars in past.values() for b in bars)
    schedule: dict[date, Selection] = {}
    selected: tuple[str, ...] = ()
    ended: set[str] = set()
    for day in sorted(history.sessions):
        eligible = (
            set(market.eligible(day)) if market and market.membership else past.keys()
        )
        ended.update(history.terminals.get(day, set()))
        if ended:
            eligible = set(eligible) - ended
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
        # as_of is the prior close. Today's events affect tomorrow's ranking.
        history.rebase(past, day)
        history.complete(past, day, size)
        previous = day
    return schedule
