"""Small, lazy BarData views over a validated historical universe."""

from collections import Counter
from collections.abc import Iterator, Mapping
import csv
from datetime import date, datetime, time
from pathlib import Path

import duckdb
from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData
from ..config import Config, PortfolioConfig, _pool
from . import History, Quote, Request
from .actions import load_actions


def verify(root: Path, release: dict) -> None:
    from ..governance.build import hashes

    actual = hashes(root, "*.*")
    actual.pop("manifest.json", None)
    required = {
        f"{m}{ext}"
        for m in ("CN", "US")
        for ext in (".parquet", "_membership.csv", "_securities.csv")
    }
    if (
        not required.union({"cn_actions.csv", "us_actions.csv", "US_liquidations.csv"})
        <= actual.keys()
        or release.get("files") != actual
    ):
        raise ValueError("PIT release integrity check failed")


class Daily(Mapping[date, BarData]):
    """Materialize only the rolling windows, not 2 million Python objects."""

    def __init__(
        self, req: Request, stamps: dict[date, datetime] | None = None
    ) -> None:
        self.req = req
        self.stamps = stamps
        self.symbol, venue = req.symbol.rsplit(".", 1)
        self.exchange = Exchange(venue)
        self.rows: dict[date, tuple] = {}

    def __len__(self) -> int:
        return len(self.rows)

    def __iter__(self) -> Iterator[date]:
        return iter(self.rows)

    def __contains__(self, key: object) -> bool:
        return key in self.rows

    def __getitem__(self, day: date) -> BarData:
        o, h, low, c, v = self.rows[day]
        stamp = (
            self.stamps[day]
            if self.stamps is not None
            else datetime.combine(day, time.min, self.req.rules.tz)
        )
        return BarData(
            gateway_name="RESEARCH",
            symbol=self.symbol,
            exchange=self.exchange,
            datetime=stamp,
            interval=Interval.DAILY,
            open_price=o,
            high_price=h,
            low_price=low,
            close_price=c,
            volume=v,
        )


def prepare_pit(
    config: Config,
    portfolio: PortfolioConfig,
    root: Path,
    history: History,
    dates: list[date],
    release: dict,
) -> History:
    verify(root, release)
    code = portfolio.rules.code
    meta = release["markets"][code]
    if (
        not history.daily_only
        or str(config.start) < meta["first"]
        or str(config.end) > meta["last"]
        or portfolio.suspensions
        or dates[0] < date(2016, 1, 1)
    ):
        raise ValueError(
            "PIT requires daily data within release bounds and native suspension flags"
        )
    symbols, lots, membership = _pool(
        {"universe_csv": code + "_membership.csv"}, config.start, config.end, root
    )
    if membership != portfolio.membership or portfolio.lots != {
        s: lots[s] for s in symbols
    }:
        raise ValueError("PIT requires the exact released membership and lot sizes")
    history.pit = True
    history.index_name = meta["index"]
    history.actions = load_actions(
        root, set(symbols), dates[0], dates[-1], code.lower() + "_actions.csv"
    )
    with (root / f"{code}_securities.csv").open(encoding="utf-8-sig") as f:
        master = {r["symbol"]: r for r in csv.DictReader(f)}
    if code == "US":
        with (root / "US_liquidations.csv").open(encoding="utf-8-sig") as f:
            for payment in csv.DictReader(f):
                paid = date.fromisoformat(payment["paid"])
                if paid in history.sessions:
                    history.liquidations.setdefault(paid, {})[payment["symbol"]] = (
                        float(payment["per_share"])
                    )
    stamps = {d: datetime.combine(d, time.min, portfolio.rules.tz) for d in dates}
    daily = {
        s: Daily(Request(s, portfolio.rules, "1d", dates[0], dates[-1], {}), stamps)
        for s in symbols
    }
    history.daily.update(daily)
    flags: dict[str, Counter] = {s: Counter() for s in symbols}
    known: dict[str, set[date]] = {s: set() for s in symbols}
    with duckdb.connect(config={"threads": 2, "memory_limit": "180MB"}) as db:
        cursor = db.execute(
            """select symbol,d,o,h,l,c,v,quality from read_parquet(?)
            where d between ? and ? and symbol in (select unnest(?))""",
            [
                str(root / f"{code}.parquet"),
                dates[0],
                dates[-1],
                [*symbols, history.index_name],
            ],
        )
        while batch := cursor.fetchmany(16000):
            for s, d, o, h, low, c, v, state in batch:
                if d not in stamps:
                    raise ValueError(f"Unexpected PIT session {d}")
                if s == history.index_name:
                    if config.raw.get("benchmarks") and d in history.sessions:
                        history.index[d] = Quote(stamps[d], o, h, low, c, v)
                    continue
                flags[s][state] += 1
                if state != "quarantine":
                    known[s].add(d)
                if state not in ("suspended", "quarantine", "no_volume"):
                    if code == "CN":
                        o, h, low, c = (
                            round(o, 2),
                            round(h, 2),
                            round(low, 2),
                            round(c, 2),
                        )
                    daily[s].rows[d] = o, h, low, c, v
    if config.raw.get("benchmarks") and history.index.keys() != history.sessions.keys():
        raise ValueError("Incomplete PIT index")

    for s in symbols:
        row = master[s]
        first = date.fromisoformat(row["first_bar"])
        end = (
            date.fromisoformat(row["end_exclusive"])
            if row["end_exclusive"]
            else date.max
        )
        if end <= dates[-1]:
            history.terminals.setdefault(max(end, min(history.sessions)), set()).add(s)
            settlement = date.fromisoformat(row["settlement"])
            if settlement in history.sessions:
                cash = float(row["recovery"]) if row["recovery"] else None
                history.settlements.setdefault(settlement, {})[s] = (
                    cash,
                    row["terminal_type"],
                )
        expected = [d for d in dates if first <= d < end]
        missing = [d for d in expected if d not in known[s]]
        streak = longest = 0
        for d in expected:
            streak = 0 if d in known[s] else streak + 1
            longest = max(streak, longest)
        entry = max(
            config.start, min(d for d, group in membership.items() if s in group)
        )
        warm = sum(d < entry for d in daily[s])
        notes = []
        if warm < config.warmup:
            notes.append(f"入池前可用 {warm} 日；指标按实际窗口等待")
        if flags[s]["basis_watch"]:
            notes.append("跨源价格单位不一致，以 Yahoo 单一口径近似")
        if missing:
            notes.append("缺失或隔离，不参与撮合")
        if end in history.sessions:
            notes.append(
                f"终止 {end}，{row['terminal_type']}，策略 {portfolio.terminal_policy}"
            )
        coverage = 1 - len(missing) / len(expected) if expected else 0
        blocked = coverage < 0.99 or longest > 3
        history.quality.append(
            dict(
                market=code,
                symbol=s,
                interval="1d",
                expected=len(expected),
                valid=len(known[s]),
                tradable=len(daily[s]),
                coverage=coverage,
                longest_gap_days=longest,
                status="BLOCKED" if blocked else ("WARN" if notes else "OK"),
                sources="PIT",
                quality_counts="; ".join(
                    f"{k}:{n}" for k, n in sorted(flags[s].items())
                ),
                conflicts=flags[s]["quarantine"],
                notes="; ".join(notes),
                missing="; ".join(map(str, missing)),
                action="see PIT release",
                splits="",
            )
        )
    return history
