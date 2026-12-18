"""Providers return local bar starts and unadjusted cash events, never adjusted closes."""

import csv
from dataclasses import dataclass, replace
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
    # 0: no split; positive: new shares per old share; True: unknown ratio.
    split: float = 0.0
    source: str = "legacy"
    updated_at: str = ""
    quality: str = "unverified"
    factor: float = 1.0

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
                    self.split,
                    self.factor,
                )
            )
            and 0 < self.low <= min(self.open, self.close)
            and max(self.open, self.close) <= self.high
            and self.volume >= 0
            and self.dividend >= 0
            and self.split >= 0
            and self.factor > 0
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


INDEX_TICKERS = {"HSI": "^HSI", "SP500": "^GSPC"}


def yahoo_ticker(vt: str) -> str:
    if vt in INDEX_TICKERS:
        return INDEX_TICKERS[vt]
    symbol, venue = vt.rsplit(".", 1)
    if venue == "SEHK":
        return f"{int(symbol):04d}.HK"
    if venue in ("SSE", "SZSE"):
        return symbol + (".SS" if venue == "SSE" else ".SZ")
    return symbol.replace(".", "-")


class YahooHistory:
    def __init__(self, host: str = "query1.finance.yahoo.com") -> None:
        self.host = host

    def fetch(self, req: Request) -> list[Quote]:
        tz = req.rules.tz
        ticker = yahoo_ticker(req.symbol)
        start = datetime.combine(req.first, time.min, tz)
        end = datetime.combine(req.last + timedelta(days=1), time.min, tz)
        data = get_json(
            f"https://{self.host}/v8/finance/chart/{ticker}",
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
        splits: dict[datetime, float] = {}
        if req.daily:
            for d in events.get("dividends", {}).values():
                stamp = datetime.combine(
                    datetime.fromtimestamp(d["date"], tz), time.min, tz
                )
                dividends[stamp] = dividends.get(stamp, 0) + float(d["amount"])
            for s in events.get("splits", {}).values():
                when = datetime.combine(
                    datetime.fromtimestamp(s["date"], tz), time.min, tz
                )
                numerator, denominator = s.get("numerator"), s.get("denominator")
                splits[when] = (
                    float(numerator) / float(denominator)
                    if numerator and denominator
                    else 1.0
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
                    split=splits.get(stamp, 0.0),
                )
            )
        if (set(splits) | set(dividends)) - {b.stamp for b in bars}:
            raise ValueError(f"Corporate action without daily price: {ticker}")
        return bars


class EastmoneyIndex:
    def fetch(self, req: Request) -> list[Quote]:
        data = get_json(
            "https://push2his.eastmoney.com/api/qt/stock/kline/get",
            {
                "secid": "1.000300",
                "klt": 101,
                "fqt": 0,
                "beg": req.first.strftime("%Y%m%d"),
                "end": req.last.strftime("%Y%m%d"),
                "lmt": 10000,
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57",
            },
        )
        if not isinstance(data, dict) or data["data"]["code"] != "000300":
            raise ValueError("Invalid CSI300 response")
        bars = []
        for row in data["data"]["klines"]:
            day, op, cl, hi, lo, volume, *_ = row.split(",")
            stamp = datetime.fromisoformat(day).replace(tzinfo=req.rules.tz)
            if req.first <= stamp.date() <= req.last:
                bars.append(
                    Quote(
                        stamp, float(op), float(hi), float(lo), float(cl), float(volume)
                    )
                )
        return bars


class TencentIndex:
    """CSI 300 price index. The endpoint caps the number of rows per request."""

    def fetch(self, req: Request) -> list[Quote]:
        bars = []
        for year in range(req.first.year, req.last.year + 1, 2):
            data = get_json(
                "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                {"param": f"sh000300,day,{year}-01-01,{year + 1}-12-31,640,qfq"},
            )
            if not isinstance(data, dict):
                raise ValueError("Invalid Tencent response")
            for day, op, cl, hi, lo, volume, *_ in data["data"]["sh000300"]["day"]:
                stamp = datetime.fromisoformat(day).replace(tzinfo=req.rules.tz)
                if req.first <= stamp.date() <= req.last:
                    bars.append(
                        Quote(
                            stamp,
                            float(op),
                            float(hi),
                            float(lo),
                            float(cl),
                            float(volume),
                        )
                    )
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


class TencentHourly:
    """Short rolling China fallback. Timestamps are bar ends, volume is in lots."""

    def fetch(self, req: Request) -> list[Quote]:
        ticker, exchange = req.symbol.split(".")
        symbol = ("sh" if exchange == "SSE" else "sz") + ticker
        data = get_json(
            "https://ifzq.gtimg.cn/appstock/app/kline/mkline",
            {"param": f"{symbol},m60,,320"},
        )
        if not isinstance(data, dict):
            raise ValueError(f"No Tencent data for {ticker}")
        bars = []
        for label, op, cl, hi, lo, volume, *_ in data["data"][symbol]["m60"]:
            end = datetime.strptime(label, "%Y%m%d%H%M").replace(tzinfo=req.rules.tz)
            if end in req.labels:
                bars.append(
                    Quote(
                        req.labels[end],
                        float(op),
                        float(hi),
                        float(lo),
                        float(cl),
                        round(float(volume) * 100),
                    )
                )
        return bars


class CsvHistory:
    def __init__(self, root: Path) -> None:
        self.root = root

    def fetch(self, req: Request) -> list[Quote]:
        path = self.root / f"{req.symbol}.{req.interval}.csv"
        bars = []
        ratios: dict[datetime, float] = {}
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                stamp = datetime.fromisoformat(row["datetime"])
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=req.rules.tz)
                stamp = stamp.astimezone(req.rules.tz)
                if req.daily:
                    stamp = datetime.combine(stamp, time.min, req.rules.tz)
                ratio = float(row.get("split") or 0)
                if ratio not in (0, 1):
                    if (
                        not req.daily
                        or not isfinite(ratio)
                        or ratio <= 0
                        or ratios.setdefault(stamp, ratio) != ratio
                    ):
                        raise ValueError(f"Invalid daily split at {stamp}")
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
                            ratios.get(stamp, 0.0),
                        )
                    )
        # Raw CSVs use actual trading units. Scale only bars before an ex-date;
        # inspect the full file so partial imports have the same price basis.
        if ratios:
            for i, bar in enumerate(bars):
                scale = 1.0
                for ex_day, ratio in ratios.items():
                    if bar.stamp < ex_day:
                        scale *= ratio
                bars[i] = replace(
                    bar,
                    open=bar.open / scale,
                    high=bar.high / scale,
                    low=bar.low / scale,
                    close=bar.close / scale,
                    volume=bar.volume * scale,
                    dividend=bar.dividend / scale,
                    factor=1 / scale,
                )
        return bars
