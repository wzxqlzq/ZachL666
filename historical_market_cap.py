from __future__ import annotations

import csv
from bisect import bisect_right
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import requests


YUAN_PER_YI = 100_000_000


@dataclass(frozen=True)
class HistoricalMarketCapPoint:
    trade_date: date
    market_cap: float


class HistoricalMarketCapStore:
    def __init__(self, root: str | Path = "data/offline/historical_market_caps"):
        self.root = Path(root)

    def load(self, symbol: str) -> list[HistoricalMarketCapPoint]:
        path = self._path(symbol)
        if not path.exists():
            return []
        points: list[HistoricalMarketCapPoint] = []
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    points.append(
                        HistoricalMarketCapPoint(
                            trade_date=datetime.strptime(row["date"], "%Y-%m-%d").date(),
                            market_cap=float(row["market_cap"]),
                        )
                    )
                except (KeyError, TypeError, ValueError):
                    continue
        return sorted(points, key=lambda point: point.trade_date)

    def save(self, symbol: str, points: list[HistoricalMarketCapPoint]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(symbol)
        merged = {point.trade_date: point for point in self.load(symbol)}
        for point in points:
            if point.market_cap > 0:
                merged[point.trade_date] = point
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["date", "symbol", "market_cap"])
            writer.writeheader()
            for point in sorted(merged.values(), key=lambda item: item.trade_date):
                writer.writerow(
                    {
                        "date": point.trade_date.isoformat(),
                        "symbol": symbol,
                        "market_cap": f"{point.market_cap:.0f}",
                    }
                )

    def latest_date(self, symbol: str) -> date | None:
        points = self.load(symbol)
        return points[-1].trade_date if points else None

    def _path(self, symbol: str) -> Path:
        return self.root / f"{symbol}.csv"


class AkshareHistoricalMarketCapProvider:
    def __init__(self, period: str = "近十年", timeout: float | None = 15, ak_client=None):
        if ak_client is None:
            try:
                import akshare as ak  # type: ignore
            except ImportError as exc:
                raise RuntimeError("Install akshare before using AkshareHistoricalMarketCapProvider") from exc
            ak_client = ak
        self.ak = ak_client
        self.period = period
        self.timeout = timeout

    def load_market_caps(self, symbol: str) -> list[HistoricalMarketCapPoint]:
        with self._requests_timeout():
            frame = self.ak.stock_zh_valuation_baidu(
                symbol=symbol.split(".")[0],
                indicator="总市值",
                period=self.period,
            )
        points: list[HistoricalMarketCapPoint] = []
        for row in _records(frame):
            raw_date = _value(row, "date", "日期")
            raw_value = _value(row, "value", "总市值")
            if raw_date is None or raw_value in {None, ""}:
                continue
            points.append(
                HistoricalMarketCapPoint(
                    trade_date=_parse_date(raw_date),
                    market_cap=float(raw_value) * YUAN_PER_YI,
                )
            )
        return sorted(points, key=lambda point: point.trade_date)

    @contextmanager
    def _requests_timeout(self):
        if self.timeout is None:
            yield
            return

        original_get = requests.get
        original_post = requests.post

        def get(*args, **kwargs):
            kwargs.setdefault("timeout", self.timeout)
            return original_get(*args, **kwargs)

        def post(*args, **kwargs):
            kwargs.setdefault("timeout", self.timeout)
            return original_post(*args, **kwargs)

        with patch("requests.get", side_effect=get), patch("requests.post", side_effect=post):
            yield


class CachedHistoricalMarketCapProvider:
    def __init__(
        self,
        store: HistoricalMarketCapStore,
        provider: AkshareHistoricalMarketCapProvider,
        *,
        refresh: bool = False,
    ):
        self.store = store
        self.provider = provider
        self.refresh = refresh
        self._cache: dict[str, tuple[list[date], list[HistoricalMarketCapPoint]]] = {}

    def market_cap(self, symbol: str, as_of: date) -> float:
        dates, points = self._points(symbol)
        if not dates:
            return 0.0
        index = bisect_right(dates, as_of) - 1
        if index < 0:
            return 0.0
        return points[index].market_cap

    def _points(self, symbol: str) -> tuple[list[date], list[HistoricalMarketCapPoint]]:
        if symbol in self._cache:
            return self._cache[symbol]
        points = [] if self.refresh else self.store.load(symbol)
        if not points:
            points = self.provider.load_market_caps(symbol)
            self.store.save(symbol, points)
        dates = [point.trade_date for point in points]
        self._cache[symbol] = (dates, points)
        return dates, points


def _records(frame) -> list[dict]:
    if hasattr(frame, "to_dict"):
        return frame.to_dict("records")
    return list(frame)


def _value(row: dict, *names: str):
    for name in names:
        if name in row:
            return row[name]
    return None


def _parse_date(raw) -> date:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, datetime):
        return raw.date()
    return datetime.strptime(str(raw), "%Y-%m-%d").date()
