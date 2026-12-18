"""Input validation and resolution of rolling windows to reproducible dates."""

from calendar import monthrange
import csv
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from itertools import product
import json
from math import isfinite
from pathlib import Path
import re

from vnpy.trader.constant import Exchange
from .markets import MARKETS, MarketRules


@dataclass(frozen=True)
class TurtleSettings:
    name: str = "turtle"
    entry_window: int = 55
    exit_window: int = 20
    atr_window: int = 20
    risk_per_trade: float = 0.01
    stop_atr_multiple: float = 2

    @property
    def history(self) -> int:
        return max(self.entry_window, self.exit_window, self.atr_window + 1)


@dataclass(frozen=True)
class DualMASettings:
    name: str = "dual_ma"
    fast: int = 10
    slow: int = 30
    atr_window: int = 20
    risk_per_trade: float = 0.01
    stop_atr_multiple: float = 2

    @property
    def history(self) -> int:
        return max(self.slow, self.atr_window + 1)


@dataclass(frozen=True)
class FixedSettings:
    name: str = "fixed"
    frequency: str = "daily"

    @property
    def history(self) -> int:
        return 0


@dataclass(frozen=True)
class RankSettings:
    name: str
    frequency: str = "daily"
    lookback: int = 20
    top_n: int = 2

    @property
    def history(self) -> int:
        return self.lookback if self.name == "near_high" else self.lookback + 1


@dataclass(frozen=True)
class MomentumSettings(RankSettings):
    name: str = "momentum"


@dataclass(frozen=True)
class TrendSettings:
    name: str = "trend"
    frequency: str = "daily"
    fast: int = 50
    slow: int = 120
    top_n: int | None = None

    @property
    def history(self) -> int:
        return self.slow


SelectionSettings = FixedSettings | RankSettings | TrendSettings
TradingSettings = TurtleSettings | DualMASettings


@dataclass(frozen=True)
class Experiment:
    selector_id: str
    strategy_id: str
    selector: SelectionSettings
    strategy: TradingSettings

    @property
    def key(self) -> str:
        return f"{self.selector_id}__{self.strategy_id}"


@dataclass(frozen=True)
class Execution:
    commission_bps: float = 5
    slippage_bps: float = 5
    fill_model: str = "next_bar_open"


@dataclass(frozen=True)
class PortfolioConfig:
    rules: MarketRules
    initial_cash: float
    lots: dict[str, int]
    execution: Execution
    membership: dict[date, tuple[str, ...]] = field(default_factory=dict)
    suspensions: dict[str, list[tuple[date, date]]] = field(default_factory=dict)
    terminal_policy: str = "strict"

    def eligible(self, day: date) -> tuple[str, ...]:
        if not self.membership:
            return tuple(self.lots)
        key = max((d for d in self.membership if d <= day), default=None)
        return self.membership[key] if key else ()


@dataclass(frozen=True)
class Config:
    raw: dict
    start: date
    end: date
    markets: list[PortfolioConfig]
    experiments: tuple[Experiment, ...]

    @property
    def batch(self) -> bool:
        return "strategies" in self.raw

    @property
    def strategy(self) -> TurtleSettings:
        """Single-run API retained for the original report."""
        strategy = self.experiments[0].strategy
        if self.batch or not isinstance(strategy, TurtleSettings):
            raise ValueError("Use experiments to access batch strategies")
        return strategy

    @property
    def warmup(self) -> int:
        return max(
            120,
            max(max(e.selector.history, e.strategy.history) for e in self.experiments),
        )


def _positive(*values: int) -> None:
    if any(type(n) is not int or n < 1 for n in values):
        raise ValueError("Expected positive integer windows and top_n")


def _trade(spec: dict) -> TradingSettings:
    name = spec.get("name", "turtle")
    cfg: TradingSettings
    if name == "turtle":
        cfg = TurtleSettings(**spec)
        _positive(cfg.entry_window, cfg.exit_window)
    elif name == "dual_ma":
        cfg = DualMASettings(**spec)
        _positive(cfg.fast, cfg.slow)
        if cfg.fast >= cfg.slow:
            raise ValueError("dual_ma requires fast < slow")
    else:
        raise ValueError(f"Unknown trading strategy: {name}")
    _positive(cfg.atr_window)
    if not 0 < cfg.risk_per_trade <= 1 or not 0 < cfg.stop_atr_multiple < float("inf"):
        raise ValueError("Invalid risk or ATR multiple")
    return cfg


def _selector(spec: dict) -> SelectionSettings:
    if spec.get("frequency", "daily") not in ("daily", "weekly"):
        raise ValueError("Expected daily or weekly frequency")
    if spec["name"] == "fixed":
        return FixedSettings(**spec)
    if spec["name"] in ("momentum", "low_volatility", "near_high"):
        ranked = (
            MomentumSettings(**spec)
            if spec["name"] == "momentum"
            else RankSettings(**spec)
        )
        _positive(ranked.lookback, ranked.top_n)
        if ranked.name == "low_volatility" and ranked.lookback < 2:
            raise ValueError("low_volatility needs at least two daily returns")
        return ranked
    if spec["name"] == "trend":
        trend = TrendSettings(**spec)
        _positive(trend.fast, trend.slow)
        if trend.top_n is not None:
            _positive(trend.top_n)
        if trend.fast >= trend.slow:
            raise ValueError("trend requires fast < slow")
        return trend
    raise ValueError(f"Unknown selector: {spec['name']}")


def _experiments(raw: dict) -> tuple[tuple[Experiment, ...], dict]:
    if not {"strategies", "selectors", "pairs"}.intersection(raw):
        settings = _trade(raw.get("strategy", {}))
        if not isinstance(settings, TurtleSettings):
            raise ValueError(
                "Use selectors and strategies for a multi-strategy configuration"
            )
        legacy = Experiment("fixed", "turtle", FixedSettings(), settings)
        return (legacy,), {"strategy": asdict(settings)}
    if "strategy" in raw:
        raise ValueError("Do not mix singular and batch settings")
    for axis in ("selectors", "strategies"):
        profiles = raw.get(axis)
        if not isinstance(profiles, dict) or not profiles:
            raise ValueError(f"Expected nonempty {axis} profiles")
        for key, spec in profiles.items():
            if (
                not re.fullmatch("[a-z][a-z0-9_-]{0,47}", key)
                or "__" in key
                or key.endswith("_")
            ):
                raise ValueError(f"Invalid profile id: {key}")
            if not isinstance(spec, dict) or "name" not in spec:
                raise ValueError(f"Expected a named profile: {key}")
    selectors = {key: _selector(spec) for key, spec in raw["selectors"].items()}
    strategies = {key: _trade(spec) for key, spec in raw["strategies"].items()}
    pairs = raw.get("pairs")
    if "pairs" not in raw:
        pairs = [list(p) for p in product(selectors, strategies)]
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("Expected nonempty pairs")
    experiments: list[Experiment] = []
    seen = set()
    for pair in pairs:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(x, str) for x in pair)
        ):
            raise ValueError("Expected pairs of [selector_id, strategy_id]")
        s, t = pair
        if s not in selectors or t not in strategies or (s, t) in seen:
            raise ValueError(f"Unknown or duplicate combination: {pair}")
        seen.add((s, t))
        experiments.append(Experiment(s, t, selectors[s], strategies[t]))
    return tuple(experiments), {
        "selectors": {
            key: {k: x for k, x in asdict(v).items() if x is not None}
            for key, v in selectors.items()
        },
        "strategies": {key: asdict(v) for key, v in strategies.items()},
        "pairs": pairs,
    }


def _pool(
    spec: dict, start: date, end: date, base: Path
) -> tuple[list[str], dict[str, int], dict[date, tuple[str, ...]]]:
    lots = dict(spec.get("lot_sizes", {}))
    snapshots = spec.get("membership", {})
    symbols = spec.get("symbols", [])
    if "universe_csv" in spec:
        if "symbols" in spec or "membership" in spec:
            raise ValueError("universe_csv replaces symbols and membership")
        groups: dict[str, list[str]] = {}
        with (base / spec["universe_csv"]).open(
            encoding="utf-8-sig", newline=""
        ) as stream:
            for row in csv.DictReader(stream):
                vt = row["symbol"].strip()
                groups.setdefault(row.get("effective", "").strip(), []).append(vt)
                if row.get("lot_size"):
                    lot = int(row["lot_size"])
                    if lots.setdefault(vt, lot) != lot:
                        raise ValueError(f"Inconsistent lot size for {vt}")
        symbols = groups.pop("", [])
        if symbols and groups:
            raise ValueError("Cannot mix fixed and dated universes")
        snapshots = groups
    if not snapshots:
        return symbols, lots, {}
    dated = {date.fromisoformat(k): tuple(v) for k, v in snapshots.items()}
    if min(dated) > start:
        raise ValueError("No membership snapshot in effect at start")
    first = max(d for d in dated if d <= start)
    active = {d: dated[d] for d in sorted(dated) if first <= d <= end}
    if any(not group or len(set(group)) != len(group) for group in active.values()):
        raise ValueError("Empty or duplicate membership")
    return sorted({s for group in active.values() for s in group}), lots, active


def parse_config(
    raw: dict, today: date | None = None, base: Path = Path(".")
) -> Config:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", raw["name"]) or raw.get("interval") not in (
        "1h",
        "1d",
    ):
        raise ValueError("Invalid run name or interval (expected 1h or 1d)")
    if not isinstance(raw.get("benchmarks", False), bool):
        raise ValueError("benchmarks must be boolean")
    if not raw["markets"]:
        raise ValueError("No markets configured")
    # Exclude partially completed trading days even around midnight in Asia.
    today = today or min(datetime.now(MARKETS[k].tz).date() for k in raw["markets"])
    if "start" in raw or "end" in raw:
        start, end = date.fromisoformat(raw["start"]), date.fromisoformat(raw["end"])
    else:
        months = raw.get("lookback_months", 6)
        if type(months) is not int or months < 1:
            raise ValueError("lookback_months must be a positive integer")
        y, m = divmod(today.year * 12 + today.month - 1 - months, 12)
        start = date(y, m + 1, min(today.day, monthrange(y, m + 1)[1]))
        end = today - timedelta(days=1)
    if start > end or end >= today:
        raise ValueError("Specify a valid historical interval ending before today")
    if "selector" in raw:
        raise ValueError("Use selectors and strategies for dynamic selection")
    experiments, profiles = _experiments(raw)

    markets = []
    for code, spec in raw["markets"].items():
        rules = MARKETS[code]
        cash = float(spec["initial_cash"])
        if spec["currency"] != rules.currency or not isfinite(cash) or cash <= 0:
            raise ValueError(f"Invalid currency or initial cash for {code}")
        execution = Execution(**(raw.get("execution", {}) | spec.get("execution", {})))
        if execution.fill_model != "next_bar_open" or not all(
            0 <= n < 10000 for n in (execution.commission_bps, execution.slippage_bps)
        ):
            raise ValueError("Invalid execution parameters")
        lots: dict[str, int] = {}
        symbols, sizes, membership = _pool(spec, start, end, base)
        for vt in symbols:
            ticker, venue = vt.rsplit(".", 1)
            pattern = {"CN": r"[0-9]{6}", "HK": r"[0-9]{5}", "US": r"[A-Z][A-Z0-9.-]*"}[
                code
            ]
            if (
                Exchange(venue) not in rules.exchanges
                or not re.fullmatch(pattern, ticker)
                or vt in lots
            ):
                raise ValueError(f"Invalid or duplicate symbol: {vt}")
            lot = sizes.get(vt, rules.default_lot)
            if type(lot) is not int or lot <= 0:
                raise ValueError(f"Provide positive lot_sizes for {vt}")
            lots[vt] = lot
        if not lots:
            raise ValueError(f"Empty universe for {code}")
        suspensions = {}
        for symbol, windows in spec.get("suspensions", {}).items():
            ranges = [
                (date.fromisoformat(a), date.fromisoformat(b)) for a, b in windows
            ]
            if symbol not in lots or any(a > b for a, b in ranges):
                raise ValueError(f"Invalid suspension: {symbol}")
            suspensions[symbol] = ranges
        policy = spec.get("terminal_policy", "strict")
        if policy not in ("strict", "zero", "last_mark"):
            raise ValueError("terminal_policy must be strict, zero or last_mark")
        markets.append(
            PortfolioConfig(
                rules, cash, lots, execution, membership, suspensions, policy
            )
        )
    snapshot = {
        **raw,
        "start": str(start),
        "end": str(end),
        **profiles,
        "markets": {},
    }
    for market in markets:
        snapshot["markets"][market.rules.code] = {
            "currency": market.rules.currency,
            "initial_cash": market.initial_cash,
            "symbols": list(market.lots),
            "lot_sizes": market.lots,
            **(
                {"terminal_policy": market.terminal_policy}
                if market.terminal_policy != "strict"
                else {}
            ),
            "execution": asdict(market.execution),
            "membership": {str(d): list(v) for d, v in market.membership.items()},
            "suspensions": {
                s: [[str(a), str(b)] for a, b in windows]
                for s, windows in market.suspensions.items()
            },
        }
    return Config(snapshot, start, end, markets, experiments)


def load_config(path: Path) -> Config:
    return parse_config(
        json.loads(path.read_text(encoding="utf-8-sig")), base=path.parent
    )
