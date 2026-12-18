"""Prepare and audit all expected local trading slots before starting a simulation."""

from dataclasses import dataclass, field, replace
from collections import Counter
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path

import requests

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData

from ..config import Config, PortfolioConfig
from ..markets import Slot
from .actions import Events, load_actions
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
INDEX_NAMES = {*INDEX.values(), "NDX"}


@dataclass
class History:
    daily: dict[str, Mapping[date, BarData]] = field(default_factory=dict)
    hourly: dict[str, dict[datetime, BarData]] = field(default_factory=dict)
    dividends: dict[tuple[str, date], float] = field(default_factory=dict)
    sessions: dict[date, list[Slot]] = field(default_factory=dict)
    quality: list[dict] = field(default_factory=list)
    index: dict[date, Quote] = field(default_factory=dict)
    daily_only: bool = False
    governed: bool = False
    actions: Events = field(default_factory=dict)
    index_name: str = ""
    pit: bool = False
    terminals: dict[date, set[str]] = field(default_factory=dict)
    liquidations: dict[date, dict[str, float]] = field(default_factory=dict)
    settlements: dict[date, dict[str, tuple[float | None, str]]] = field(
        default_factory=dict
    )

    def completed(self, size: int) -> dict[str, list[BarData]]:
        """Each replay owns its window, including events during warm-up."""
        start = min(self.sessions)
        past = {
            s: [days[d] for d in sorted(k for k in days if k < start)[-size:]]
            if size
            else []
            for s, days in self.daily.items()
        }
        for d in sorted(self.actions):
            if d < start:
                self.rebase(past, d)
        return past

    def rebase(self, past: dict[str, list[BarData]], day: date) -> None:
        for action in self.actions.get(day, []):
            past[action.symbol] = [action.rebase(b) for b in past[action.symbol]]

    def complete(self, past: dict[str, list[BarData]], day: date, size: int) -> None:
        if size:
            for s, bars in self.daily.items():
                if day in bars:
                    past[s].append(bars[day])
                    del past[s][:-size]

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
        name = (
            source.host if isinstance(source, YahooHistory) else type(source).__name__
        )
        for bar in fetched:
            if bar.stamp not in expected or not bar.valid():
                notes.append(f"invalid {bar.stamp.isoformat()}")
                continue
            if bar.source == "legacy":
                bar = replace(bar, source=name)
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
    states = Counter(q.quality for q in quotes.values())
    conflicts = sum(n for state, n in states.items() if state.endswith("conflict"))
    if conflicts:
        notes = [*notes, f"跨源或周期差异 {conflicts} 条，保留原价"]
    if states["reference_invalid"]:
        notes = [*notes, "参考行情未通过校验"]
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
    zeros = 0
    if req.daily and req.symbol not in INDEX_NAMES:
        zeros = sum(quotes[k].volume == 0 for k in valid)
        if zeros:
            notes = [*notes, f"{zeros} 个零成交量日，不参与指标和日线撮合"]
    if req.symbol in INDEX_NAMES and min(expected) not in valid:
        issues.append("missing first index open")
    return dict(
        market=req.rules.code,
        symbol=req.symbol,
        interval=req.interval,
        expected=len(expected),
        valid=len(valid),
        tradable=len(valid) - zeros if req.symbol not in INDEX_NAMES else "",
        coverage=coverage,
        longest_gap_days=longest,
        status="BLOCKED" if issues else ("WARN" if notes or missing else "OK"),
        sources="; ".join(sorted({q.source for q in quotes.values()})),
        quality_counts="; ".join(f"{k}:{v}" for k, v in sorted(states.items())),
        conflicts=conflicts,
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
    governed = (root / "manifest.json").is_file()
    if governed and (download or csv_root or refresh):
        raise ValueError("Read-only governed release; update the raw cache and rebuild")
    history = History(sessions=sessions, daily_only=daily_only, governed=governed)
    store = HistoryStore(root)
    labels = {
        (s.end if rules.code == "CN" else s.source_start): s.start
        for slots in sessions.values()
        for s in slots
    }
    dates = [*before, *sessions]
    symbols = list(portfolio.lots)
    release = json.loads((root / "manifest.json").read_text("utf8")) if governed else {}
    schema = release.get("schema")
    if schema == 4:
        from .pit import prepare_pit

        return prepare_pit(config, portfolio, root, history, dates, release)
    if portfolio.terminal_policy != "strict":
        raise ValueError("Terminal scenarios require a PIT release")
    filename = f"{rules.code.lower()}_actions.csv"
    dynamic = (root / filename).exists()
    history.index_name = INDEX[rules.code]
    if schema in (2, 3):
        if (
            not dynamic
            or rules.code != {2: "CN", 3: "US"}[schema]
            or release.get("events", {}).get(filename)
            != sha256((root / filename).read_bytes()).hexdigest()
        ):
            raise ValueError("Wrong market or corporate action integrity check failed")
        if schema == 2:
            for symbol in symbols:
                span = release["verified"].get(symbol)
                if not span or max(sessions) > date.fromisoformat(span["last"]):
                    raise ValueError(f"{symbol}: beyond verified corporate actions")
        else:
            if not daily_only or max(sessions) > date.fromisoformat(release["as_of"]):
                raise ValueError(
                    "NDX release only covers daily data through " + release["as_of"]
                )
            history.index_name = "NDX"
        history.actions = load_actions(
            root, set(symbols), dates[0], dates[-1], filename
        )
    elif dynamic:
        raise ValueError("Corporate actions require a governed release")
    if config.raw.get("benchmarks"):
        symbols.append(history.index_name)
    first_entry: dict[str, date] = {}
    if portfolio.membership:
        for day in sessions:
            for symbol in portfolio.eligible(day):
                first_entry.setdefault(symbol, day)
    for vt in symbols:
        is_index = vt == history.index_name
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
            if schema == 3:
                flags = Counter(
                    q.quality
                    for q in quotes.values()
                    if q.quality in {"price_watch", "nasdaq_only", "yahoo_only"}
                )
                if flags:
                    notes.append(
                        "价格差异或单源："
                        + ", ".join(f"{k}={n}" for k, n in sorted(flags.items()))
                    )
                if not is_index and any(
                    q.quality == "volume_watch" for q in quotes.values()
                ):
                    notes.append("存在量差，仅按日线价格策略验收")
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
                if dynamic and any(
                    q.dividend or (schema == 2 and q.split) or q.factor != 1
                    for q in valid
                ):
                    raise ValueError(
                        f"{vt}: adjusted quotes or duplicate cash events in raw release"
                    )
                history.daily[vt] = {
                    q.stamp.date(): as_bar(req, q)
                    for q in valid
                    if q.stamp.date() not in suspended and q.volume > 0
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
