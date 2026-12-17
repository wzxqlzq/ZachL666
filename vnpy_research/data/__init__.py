"""Prepare and audit all expected local trading slots before starting a simulation."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

import requests

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData

from ..config import Config, PortfolioConfig
from ..markets import Slot
from .providers import CsvHistory, HistoryProvider, Quote, SinaHistory, YahooHistory
from .store import HistoryStore
from .types import Request


@dataclass
class History:
    daily: dict[str, dict[date, BarData]] = field(default_factory=dict)
    hourly: dict[str, dict[datetime, BarData]] = field(default_factory=dict)
    dividends: dict[tuple[str, date], float] = field(default_factory=dict)
    sessions: dict[date, list[Slot]] = field(default_factory=dict)
    quality: list[dict] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return any(row["status"] == "BLOCKED" for row in self.quality)


def as_bar(req: Request, q: Quote) -> BarData:
    symbol, venue = req.symbol.rsplit(".", 1)
    # Use the same precision for both feeds, including old cached quotes.
    # Otherwise a 39.98 close can incorrectly break a high of 39.979999.
    if req.rules.code == "CN":
        q = replace(
            q,
            open=round(q.open, 2),
            high=round(q.high, 2),
            low=round(q.low, 2),
            close=round(q.close, 2),
        )
    return BarData(
        gateway_name="RESEARCH",
        symbol=symbol,
        exchange=Exchange(venue),
        datetime=q.stamp,
        interval=Interval.DAILY if req.daily else Interval.HOUR,
        open_price=q.open,
        high_price=q.high,
        low_price=q.low,
        close_price=q.close,
        volume=q.volume,
    )


def usable(req: Request, quote: Quote) -> bool:
    """Only positive-volume hourly observations are eligible for replay."""
    return quote.valid() and (req.daily or quote.volume > 0)


def update(
    store: HistoryStore,
    req: Request,
    expected: set[datetime],
    provider: HistoryProvider | None,
    refresh: bool = False,
) -> tuple[dict[datetime, Quote], list[str]]:
    existing = store.read(req)
    notes: list[str] = []
    if provider is None:
        return existing, notes
    csv = isinstance(provider, CsvHistory)
    for attempt in range(2):
        missing = expected - {
            stamp for stamp, bar in existing.items() if usable(req, bar)
        }
        if refresh and not attempt:
            missing = expected
        if not missing and not csv:
            break
        window = (
            req
            if csv
            else replace(req, first=min(missing).date(), last=max(missing).date())
        )
        try:
            fetched = provider.fetch(window)
        except (
            requests.RequestException,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            OSError,
        ) as e:
            if csv:
                raise
            notes.append(f"attempt {attempt + 1}: {e}")
            continue
        new: dict[datetime, Quote] = {}
        for bar in fetched:
            if bar.stamp not in expected or not bar.valid():
                notes.append(f"invalid {bar.stamp.isoformat()}")
                continue
            if bar.stamp in new:
                if new[bar.stamp] != bar:
                    raise ValueError(f"Conflicting quotes at {bar.stamp}")
                notes.append(f"duplicate {bar.stamp.isoformat()}")
            if csv or bar.stamp in missing:
                new[bar.stamp] = bar
        store.merge(req, list(new.values()))
        existing.update(new)
        if csv:
            break
    return existing, notes


def audit(
    req: Request,
    expected: set[datetime],
    quotes: dict[datetime, Quote],
    notes: list[str],
    start: date,
    warmup: int,
) -> dict:
    valid = {k for k, q in quotes.items() if k in expected and usable(req, q)}
    missing = sorted(expected - valid)
    zero_volume = sum(k in quotes and quotes[k].volume == 0 for k in missing)
    if zero_volume:
        notes = [*notes, f"{zero_volume} 个时段成交量为零或缺失"]
    days = {k.date() for k in valid}
    longest = streak = 0
    for d in sorted({k.date() for k in expected}):
        streak = 0 if d in days else streak + 1
        longest = max(longest, streak)
    coverage = len(valid) / len(expected)
    issues = []
    if req.daily and sum(k.date() < start for k in valid) < warmup:
        issues.append("insufficient daily warmup")
    if coverage < 0.95 or longest > 3:
        issues.append("insufficient coverage")
    if any(q.split for q in quotes.values()):
        issues.append("unhandled stock split")
    return dict(
        market=req.rules.code,
        symbol=req.symbol,
        interval=req.interval,
        expected=len(expected),
        valid=len(valid),
        coverage=coverage,
        longest_gap_days=longest,
        status="BLOCKED" if issues else ("WARN" if notes or missing else "OK"),
        notes="; ".join(issues + notes),
        missing="; ".join(d.isoformat() for d in missing),
        action="skip missing slots; carry last mark" if missing else "",
    )


def prepare(
    config: Config,
    portfolio: PortfolioConfig,
    root: Path,
    download: bool,
    csv_root: Path | None = None,
    refresh: bool = False,
) -> History:
    rules = portfolio.rules
    warmup = max(120, config.strategy.history)
    calendar = rules.sessions(
        config.start - timedelta(days=warmup * 2 + 30), config.end
    )
    before = [d for d in calendar if d < config.start][-warmup:]
    sessions = {
        d: slots for d, slots in calendar.items() if config.start <= d <= config.end
    }
    if not sessions or len(before) < warmup:
        raise ValueError("No sessions or insufficient calendar history")
    history = History(sessions=sessions)
    store = HistoryStore(root)
    labels = {
        (s.end if rules.code == "CN" else s.source_start): s.start
        for slots in sessions.values()
        for s in slots
    }
    daily = {datetime.combine(d, time.min, rules.tz) for d in [*before, *sessions]}
    for vt in portfolio.lots:
        for interval in ("1d", "1h"):
            provider: HistoryProvider | None = None
            if csv_root:
                provider = CsvHistory(csv_root)
            elif download:
                provider = (
                    SinaHistory()
                    if interval == "1h" and rules.code == "CN"
                    else YahooHistory()
                )
            expected = daily if interval == "1d" else set(labels.values())
            req = Request(
                vt, rules, interval, min(expected).date(), max(expected).date(), labels
            )
            quotes, notes = update(store, req, expected, provider, refresh)
            history.quality.append(
                audit(req, expected, quotes, notes, config.start, warmup)
            )
            valid = [
                q for q in quotes.values() if q.stamp in expected and usable(req, q)
            ]
            if req.daily:
                history.daily[vt] = {q.stamp.date(): as_bar(req, q) for q in valid}
                for q in valid:
                    if q.dividend:
                        history.dividends[vt, q.stamp.date()] = q.dividend
            else:
                history.hourly[vt] = {q.stamp: as_bar(req, q) for q in valid}
    return history
