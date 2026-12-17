"""Providers return local bar starts and unadjusted cash events, never adjusted closes."""

import csv
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from math import isfinite
from pathlib import Path
from typing import Protocol

import requests

from .types import Request


@dataclass(frozen=True)
class Quote:
    stamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    dividend: float = 0.0
    split: bool = False

    def valid(self) -> bool:
        return (
            all(
                isfinite(x)
                for x in (
                    self.open,
                    self.high,
                    self.low,
                    self.close,
                    self.volume,
                    self.dividend,
                )
            )
            and 0 < self.low <= min(self.open, self.close)
            and max(self.open, self.close) <= self.high
            and self.volume >= 0
            and self.dividend >= 0
        )


class HistoryProvider(Protocol):
    def fetch(self, req: Request) -> list[Quote]: ...


def get_json(url: str, params: dict) -> dict | list:
    r = requests.get(
        url, params=params, timeout=15, headers={"User-Agent": "Mozilla/5.0"}
    )
    r.raise_for_status()
    data: dict | list = r.json()
    return data


def yahoo_ticker(vt: str) -> str:
    symbol, venue = vt.rsplit(".", 1)
    if venue == "SEHK":
        return f"{int(symbol):04d}.HK"
    if venue in ("SSE", "SZSE"):
        return symbol + (".SS" if venue == "SSE" else ".SZ")
    return symbol.replace(".", "-")


class YahooHistory:
    def fetch(self, req: Request) -> list[Quote]:
        tz = req.rules.tz
        ticker = yahoo_ticker(req.symbol)
        start = datetime.combine(req.first, time.min, tz)
        end = datetime.combine(req.last + timedelta(days=1), time.min, tz)
        data = get_json(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}",
            {
                "interval": req.interval,
                "period1": int(start.timestamp()),
                "period2": int(end.timestamp()),
                "events": "div,splits",
                "includePrePost": "false",
            },
        )
        if not isinstance(data, dict) or not data["chart"]["result"]:
            raise ValueError(f"No Yahoo data for {ticker}")
        result = data["chart"]["result"][0]
        if result["meta"]["currency"] != req.rules.currency:
            raise ValueError(f"Currency mismatch: {ticker}")
        events = result.get("events", {})
        dividends: dict[datetime, float] = {}
        splits: set[datetime] = set()
        if req.daily:
            for d in events.get("dividends", {}).values():
                stamp = datetime.combine(
                    datetime.fromtimestamp(d["date"], tz), time.min, tz
                )
                dividends[stamp] = dividends.get(stamp, 0) + float(d["amount"])
            for s in events.get("splits", {}).values():
                splits.add(
                    datetime.combine(
                        datetime.fromtimestamp(s["date"], tz), time.min, tz
                    )
                )
        q = result["indicators"]["quote"][0]
        bars = []
        for i, seconds in enumerate(result.get("timestamp", [])):
            stamp = datetime.fromtimestamp(seconds, tz)
            if req.daily:
                stamp = datetime.combine(stamp, time.min, tz)
            else:
                if stamp not in req.labels:
                    continue  # discard closing snapshots and off-session updates
                stamp = req.labels[stamp]
            prices = [q[k][i] for k in ("open", "high", "low", "close")]
            if any(p is None for p in prices):
                continue
            bars.append(
                Quote(
                    stamp,
                    prices[0],
                    prices[1],
                    prices[2],
                    prices[3],
                    volume=q["volume"][i] or 0,
                    dividend=dividends.get(stamp, 0.0),
                    split=stamp in splits,
                )
            )
        if (splits | set(dividends)) - {b.stamp for b in bars}:
            raise ValueError(f"Corporate action without daily price: {ticker}")
        return bars


class SinaHistory:
    def fetch(self, req: Request) -> list[Quote]:
        ticker, exchange = req.symbol.split(".")
        symbol = ("sh" if exchange == "SSE" else "sz") + ticker
        days = (datetime.now(req.rules.tz).date() - req.first).days + 2
        data = get_json(
            "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
            {"symbol": symbol, "scale": 60, "ma": "no", "datalen": min(1970, days * 4)},
        )
        if not isinstance(data, list):
            raise ValueError(f"No Sina data for {ticker}")
        bars = []
        for row in data:
            end = datetime.fromisoformat(row["day"]).replace(tzinfo=req.rules.tz)
            if end in req.labels:
                bars.append(
                    Quote(
                        req.labels[end],
                        float(row["open"]),
                        float(row["high"]),
                        float(row["low"]),
                        float(row["close"]),
                        float(row["volume"]),
                    )
                )
        return bars


class CsvHistory:
    def __init__(self, root: Path) -> None:
        self.root = root

    def fetch(self, req: Request) -> list[Quote]:
        path = self.root / f"{req.symbol}.{req.interval}.csv"
        bars = []
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                stamp = datetime.fromisoformat(row["datetime"])
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=req.rules.tz)
                stamp = stamp.astimezone(req.rules.tz)
                if req.daily:
                    stamp = datetime.combine(stamp, time.min, req.rules.tz)
                if req.first <= stamp.date() <= req.last:
                    bars.append(
                        Quote(
                            stamp,
                            float(row["open"]),
                            float(row["high"]),
                            float(row["low"]),
                            float(row["close"]),
                            float(row["volume"]),
                            float(row.get("dividend") or 0),
                            float(row.get("split") or 0) not in (0, 1),
                        )
                    )
        return bars
