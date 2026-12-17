"""Input validation and resolution of rolling windows to reproducible dates."""

from calendar import monthrange
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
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


@dataclass(frozen=True)
class Config:
    raw: dict
    start: date
    end: date
    strategy: TurtleSettings
    markets: list[PortfolioConfig]


def parse_config(raw: dict, today: date | None = None) -> Config:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", raw["name"]) or raw.get("interval") != "1h":
        raise ValueError("Invalid run name or interval (expected 1h)")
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
    cfg = TurtleSettings(**raw.get("strategy", {}))
    if (
        cfg.name != "turtle"
        or not 0 < cfg.risk_per_trade <= 1
        or not 0 < cfg.stop_atr_multiple < float("inf")
        or any(
            type(n) is not int or n < 1
            for n in (cfg.entry_window, cfg.exit_window, cfg.atr_window)
        )
    ):
        raise ValueError("Invalid Turtle settings")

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
        for vt in spec["symbols"]:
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
            lot = spec.get("lot_sizes", {}).get(vt, rules.default_lot)
            if type(lot) is not int or lot <= 0:
                raise ValueError(f"Provide positive lot_sizes for {vt}")
            lots[vt] = lot
        if not lots:
            raise ValueError(f"Empty universe for {code}")
        markets.append(PortfolioConfig(rules, cash, lots, execution))
    snapshot = {
        **raw,
        "start": str(start),
        "end": str(end),
        "strategy": asdict(cfg),
        "markets": {},
    }
    for market in markets:
        snapshot["markets"][market.rules.code] = {
            "currency": market.rules.currency,
            "initial_cash": market.initial_cash,
            "symbols": list(market.lots),
            "lot_sizes": market.lots,
            "execution": asdict(market.execution),
        }
    return Config(snapshot, start, end, cfg, markets)


def load_config(path: Path) -> Config:
    return parse_config(json.loads(path.read_text(encoding="utf-8-sig")))
