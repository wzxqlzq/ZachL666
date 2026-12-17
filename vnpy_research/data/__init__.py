"""Prepare and audit all expected local trading slots before starting a simulation."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

import requests

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData

from ..config import Config, PortfolioConfig
from ..markets import Slot
from .providers import (
    CsvHistory,
    EastmoneyIndex,
    HistoryProvider,
    Quote,
    SinaHistory,
    TencentHourly,
    TencentIndex,
    YahooHistory,
)
from .store import HistoryStore
from .types import Request

INDEX = {"CN": "CSI300", "HK": "HSI", "US": "SP500"}


@dataclass
class History:
    daily: dict[str, dict[date, BarData]] = field(default_factory=dict)
    hourly: dict[str, dict[datetime, BarData]] = field(default_factory=dict)
    dividends: dict[tuple[str, date], float] = field(default_factory=dict)
    sessions: dict[date, list[Slot]] = field(default_factory=dict)
    quality: list[dict] = field(default_factory=list)
    index: dict[date, Quote] = field(default_factory=dict)
    daily_only: bool = False

    def execution_bar(self, symbol: str, stamp: datetime) -> BarData | None:
        """Resolve the current slot without duplicating daily history in memory."""
        if not self.daily_only:
            return self.hourly[symbol].get(stamp)
        bar = self.daily[symbol].get(stamp.date())
        return bar if bar and bar.volume > 0 else None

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
    fallback: HistoryProvider | None = None,
) -> tuple[dict[datetime, Quote], list[str]]:
    existing = store.read(req)
    notes: list[str] = []
    if provider is None:
        return existing, notes
    csv = isinstance(provider, CsvHistory)
    refreshed: set[datetime] = set()
    for attempt in range(2):
        missing = expected - {
            stamp for stamp, bar in existing.items() if usable(req, bar)
        }
        if refresh:
            missing = expected - refreshed
        if not missing and not csv:
            break
        window = (
            req
            if csv
            else replace(req, first=min(missing).date(), last=max(missing).date())
        )
        try:
            source = fallback if attempt and fallback else provider
            fetched = source.fetch(window)
            if source is fallback:
                notes.append(f"fallback: {type(source).__name__}")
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
        # A newly discovered split may rebase all earlier Yahoo prices. Never
        # splice a new price basis onto an old partial download.
        if (
            req.daily
            and existing
            and any(
                bar.split
                and min(existing) < stamp
                and (stamp not in existing or existing[stamp].split != bar.split)
                for stamp, bar in new.items()
            )
            and not existing.keys() <= new.keys()
        ):
            raise ValueError(
                f"{req.symbol}: new split; refresh full history in a clean data directory"
            )
        store.merge(req, list(new.values()))
        refreshed.update(new)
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
    if any(q.split == 1 or not req.daily and q.split for q in quotes.values()):
        issues.append("unknown split ratio or non-daily split")
    if req.daily and req.symbol not in INDEX.values():
        zeros = sum(q.volume == 0 for q in quotes.values())
        if zeros:
            notes = [*notes, f"{zeros} 个零成交量日，不参与日线撮合"]
    if req.symbol in INDEX.values() and min(expected) not in valid:
        issues.append("missing first index open")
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
        splits="; ".join(
            f"{q.stamp.date()}:{q.split:g}"
            for q in sorted(quotes.values(), key=lambda b: b.stamp)
            if q.split
        ),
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
    warmup = config.warmup
    calendar = rules.sessions(
        config.start - timedelta(days=warmup * 2 + 30), config.end
    )
    before = [d for d in calendar if d < config.start][-warmup:]
    sessions = {
        d: slots for d, slots in calendar.items() if config.start <= d <= config.end
    }
    if not sessions or len(before) < warmup:
        raise ValueError("No sessions or insufficient calendar history")
    daily_only = config.raw["interval"] == "1d"
    if daily_only:
        sessions = {
            d: [Slot(v[0].start, v[-1].end, v[0].start)] for d, v in sessions.items()
        }
    history = History(sessions=sessions, daily_only=daily_only)
    store = HistoryStore(root)
    labels = {
        (s.end if rules.code == "CN" else s.source_start): s.start
        for slots in sessions.values()
        for s in slots
    }
    dates = [*before, *sessions]
    symbols = list(portfolio.lots)
    if config.raw.get("benchmarks"):
        symbols.append(INDEX[rules.code])
    first_entry: dict[str, date] = {}
    if portfolio.membership:
        for day in sessions:
            for symbol in portfolio.eligible(day):
                first_entry.setdefault(symbol, day)
    for vt in symbols:
        is_index = vt == INDEX[rules.code]
        if portfolio.membership and not is_index and vt not in first_entry:
            history.daily[vt] = {}
            history.hourly[vt] = {}
            continue
        entry = first_entry.get(vt, min(sessions))
        suspended = {
            d
            for a, b in portfolio.suspensions.get(vt, [])
            for d in sessions
            if a <= d <= b
        }
        offset = dates.index(entry) - (0 if is_index else warmup)
        daily = {datetime.combine(d, time.min, rules.tz) for d in dates[offset:]}
        for interval in ("1d",) if daily_only or is_index else ("1d", "1h"):
            provider: HistoryProvider | None = None
            fallback: HistoryProvider | None = None
            if csv_root:
                provider = CsvHistory(csv_root)
            elif download:
                if vt == "CSI300":
                    provider, fallback = TencentIndex(), EastmoneyIndex()
                elif interval == "1h" and rules.code == "CN":
                    provider, fallback = SinaHistory(), TencentHourly()
                else:
                    provider, fallback = (
                        YahooHistory(),
                        YahooHistory("query2.finance.yahoo.com"),
                    )
            expected = (
                daily
                if interval == "1d"
                else {
                    s
                    for s in labels.values()
                    if s.date() >= entry and s.date() not in suspended
                }
            )
            if not expected:
                raise ValueError(f"{vt}: no tradable sessions")
            req = Request(
                vt, rules, interval, min(expected).date(), max(expected).date(), labels
            )
            if suspended and not req.daily:
                req = replace(
                    req, labels={k: v for k, v in labels.items() if v in expected}
                )
            quotes, notes = update(store, req, expected, provider, refresh, fallback)
            if suspended:
                if any(
                    q.stamp.date() in suspended and q.volume > 0
                    for q in quotes.values()
                ):
                    raise ValueError(
                        f"{vt}: positive volume during configured suspension"
                    )
                notes.append(f"已配置停牌 {len(suspended)} 个交易日，不撮合")
            history.quality.append(
                audit(req, expected, quotes, notes, entry, 0 if is_index else warmup)
            )
            valid = [
                q for q in quotes.values() if q.stamp in expected and usable(req, q)
            ]
            if is_index:
                history.index = {q.stamp.date(): q for q in valid}
            elif req.daily:
                history.daily[vt] = {
                    q.stamp.date(): as_bar(req, q)
                    for q in valid
                    if q.stamp.date() not in suspended
                }
                if (
                    not daily_only
                    and (csv_root or rules.code == "CN")
                    and any(q.split and q.stamp.date() >= entry for q in valid)
                ):
                    raise ValueError(
                        f"{vt}: mixed raw hourly and split-adjusted daily prices; use 1d"
                    )
                for q in valid:
                    if q.dividend:
                        history.dividends[vt, q.stamp.date()] = q.dividend
            else:
                history.hourly[vt] = {q.stamp: as_bar(req, q) for q in valid}
    return history
