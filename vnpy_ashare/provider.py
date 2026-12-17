"""A-share history, quote and universe adapters.

The adapters deliberately return vn.py data objects at their boundary.  This keeps
provider-specific field names and the legacy ``.SH/.SZ/.BJ`` convention outside
the rest of the application.
"""

from collections.abc import Iterator
from contextlib import contextmanager
import csv
from datetime import date, datetime, time
import logging
from pathlib import Path
from threading import Lock
import time as time_module
from typing import Any, Protocol, cast

import requests
from vnpy.trader.constant import Exchange
from vnpy.trader.object import BarData, TickData

from .base import MARKET_GATEWAY_NAME, UniverseData
from .utility import CHINA_TZ, daily_bar, split_symbol, to_legacy_symbol


class MarketDataProvider(Protocol):
    """Interface shared by online and CSV market-data providers."""

    def load_bars(
        self,
        symbol: str,
        exchange: Exchange,
        start: date,
        end: date,
    ) -> list[BarData]: ...

    def get_tick(
        self,
        symbol: str,
        exchange: Exchange,
        at: datetime | None = None,
    ) -> TickData: ...


class UniverseProvider(Protocol):
    """Interface for stock-list and market-cap providers."""

    def load_universe(self) -> list[UniverseData]: ...


def parse_market_cap(raw: object) -> float:
    """Parse the number formats used by the legacy CSV and quote providers."""

    if raw is None:
        return 0
    text = str(raw).strip().replace(",", "")
    if not text or text in {"-", "--", "None", "nan"}:
        return 0
    multiplier = 1.0
    if text.endswith("亿"):
        multiplier = 100_000_000
        text = text[:-1]
    elif text.endswith("万"):
        multiplier = 10_000
        text = text[:-1]
    try:
        return float(text) * multiplier
    except ValueError:
        return 0


def _records(frame: Any) -> list[dict[str, Any]]:
    if hasattr(frame, "to_dict"):
        return list(frame.to_dict("records"))
    return list(frame or [])


def _value(row: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in row:
            return row[name]
    return default


def _float(raw: object) -> float:
    if raw is None or raw == "" or raw == "-":
        return 0
    return float(str(raw).replace(",", ""))


def _float_or_zero(raw: object) -> float:
    try:
        return _float(raw)
    except (TypeError, ValueError):
        return 0


def _parse_date(raw: object) -> date:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = str(raw).strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return datetime.fromisoformat(text).date()


def _parse_datetime(raw: object, fallback: datetime | None = None) -> datetime:
    if isinstance(raw, datetime):
        value = raw
    elif raw:
        text = str(raw).strip()
        value = fallback or datetime.now(CHINA_TZ)
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%H:%M:%S", "%H:%M"):
            try:
                parsed = datetime.strptime(text, fmt)
                if fmt.startswith("%H"):
                    parsed = parsed.replace(
                        year=value.year, month=value.month, day=value.day
                    )
                value = parsed
                break
            except ValueError:
                continue
    else:
        value = fallback or datetime.now(CHINA_TZ)
    if value.tzinfo is None:
        return value.replace(tzinfo=CHINA_TZ)
    return value.astimezone(CHINA_TZ)


def _bar_from_row(
    row: dict[str, Any],
    symbol: str,
    exchange: Exchange,
    gateway_name: str,
    *,
    volume_multiplier: float = 1,
) -> BarData:
    return daily_bar(
        symbol=symbol,
        exchange=exchange,
        trade_date=_parse_date(_value(row, "date", "日期")),
        open_price=_float(_value(row, "open", "开盘")),
        high_price=_float(_value(row, "high", "最高")),
        low_price=_float(_value(row, "low", "最低")),
        close_price=_float(_value(row, "close", "收盘")),
        volume=_float(_value(row, "volume", "成交量", default=0)) * volume_multiplier,
        turnover=_float_or_zero(_value(row, "amount", "turnover", "成交额", default=0)),
        gateway_name=gateway_name,
    )


class CsvMarketDataProvider:
    """Read either one aggregate CSV or legacy per-symbol offline CSV files."""

    def __init__(
        self, path: str | Path, gateway_name: str = MARKET_GATEWAY_NAME
    ) -> None:
        self.path = Path(path)
        self.gateway_name = gateway_name

    def _path_for(self, symbol: str, exchange: Exchange) -> Path:
        if self.path.is_dir() or not self.path.suffix:
            legacy = to_legacy_symbol(symbol, exchange)
            candidates = (
                self.path.joinpath("daily_bars", f"{legacy}.csv"),
                self.path.joinpath(f"{legacy}.csv"),
                self.path.joinpath("daily_bars", f"{symbol}.{exchange.value}.csv"),
            )
            for candidate in candidates:
                if candidate.exists():
                    return candidate
            return candidates[0]
        return self.path

    def load_bars(
        self,
        symbol: str,
        exchange: Exchange,
        start: date,
        end: date,
    ) -> list[BarData]:
        path = self._path_for(symbol, exchange)
        if not path.exists():
            return []
        legacy = to_legacy_symbol(symbol, exchange)
        bars: list[BarData] = []
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                raw_symbol = str(row.get("symbol") or legacy).upper()
                try:
                    row_symbol, row_exchange = split_symbol(raw_symbol)
                except ValueError:
                    continue
                if (row_symbol, row_exchange) != (symbol, exchange):
                    continue
                trade_date = _parse_date(row.get("date") or row.get("日期"))
                if not start <= trade_date <= end:
                    continue
                try:
                    bar = _bar_from_row(row, symbol, exchange, self.gateway_name)
                except (TypeError, ValueError):
                    continue
                if self._valid_bar(bar):
                    bars.append(bar)
        return sorted(bars, key=lambda item: item.datetime)

    def get_tick(
        self,
        symbol: str,
        exchange: Exchange,
        at: datetime | None = None,
    ) -> TickData:
        bars = self.load_bars(symbol, exchange, date.min, date.max)
        if not bars:
            raise ValueError(f"No CSV bars found for {symbol}.{exchange.value}")
        latest = bars[-1]
        timestamp = at or datetime.combine(latest.datetime.date(), time.min, CHINA_TZ)
        return TickData(
            symbol=symbol,
            exchange=exchange,
            datetime=_parse_datetime(timestamp),
            volume=latest.volume,
            turnover=latest.turnover,
            last_price=latest.close_price,
            open_price=latest.open_price,
            high_price=latest.high_price,
            low_price=latest.low_price,
            gateway_name=self.gateway_name,
        )

    @staticmethod
    def _valid_bar(bar: BarData) -> bool:
        prices = (bar.open_price, bar.high_price, bar.low_price, bar.close_price)
        return (
            min(prices) > 0
            and bar.low_price <= bar.open_price <= bar.high_price
            and bar.low_price <= bar.close_price <= bar.high_price
            and bar.volume >= 0
            and bar.turnover >= 0
        )


OfflineCsvMarketDataProvider = CsvMarketDataProvider


class AkshareMarketDataProvider:
    """AKShare history plus the complete legacy real-time quote fallback chain."""

    _requests_patch_lock = Lock()

    def __init__(
        self,
        lookback_days: int = 500,
        adjust: str = "qfq",
        timeout: float | None = 30,
        history_source: str = "auto",
        ak_client: Any | None = None,
        gateway_name: str = MARKET_GATEWAY_NAME,
    ) -> None:
        if ak_client is None:
            try:
                import akshare as akshare_module
            except ImportError as exc:
                raise RuntimeError(
                    "Install akshare before using the AKShare provider"
                ) from exc
            ak_client = akshare_module
        self.ak: Any = ak_client
        self.lookback_days = lookback_days
        self.adjust = adjust
        self.timeout = timeout
        self.history_source = history_source
        self.gateway_name = gateway_name

    def load_bars(
        self,
        symbol: str,
        exchange: Exchange,
        start: date,
        end: date,
    ) -> list[BarData]:
        if self.history_source == "eastmoney":
            return self._load_hist(symbol, exchange, start, end)
        if self.history_source == "sina":
            return self._load_daily(symbol, exchange, start, end)
        if self.history_source != "auto":
            raise ValueError(
                f"Unsupported AKShare history source: {self.history_source}"
            )
        try:
            bars = self._load_daily(symbol, exchange, start, end)
            if not bars:
                raise ValueError("AKShare Sina history returned no bars")
            return bars
        except Exception:
            return self._load_hist(symbol, exchange, start, end)

    def _load_hist(
        self,
        symbol: str,
        exchange: Exchange,
        start: date,
        end: date,
    ) -> list[BarData]:
        frame = self.ak.stock_zh_a_hist(
            symbol=symbol,
            period="daily",
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            adjust=self.adjust,
            timeout=self.timeout,
        )
        return sorted(
            [
                _bar_from_row(
                    row,
                    symbol,
                    exchange,
                    self.gateway_name,
                    volume_multiplier=100,
                )
                for row in _records(frame)
            ],
            key=lambda item: item.datetime,
        )

    def _load_daily(
        self,
        symbol: str,
        exchange: Exchange,
        start: date,
        end: date,
    ) -> list[BarData]:
        with self._requests_timeout():
            if symbol.startswith("689") and hasattr(self.ak, "stock_zh_a_cdr_daily"):
                frame = self.ak.stock_zh_a_cdr_daily(
                    symbol=self._sina_symbol(symbol, exchange),
                    start_date=start.strftime("%Y%m%d"),
                    end_date=end.strftime("%Y%m%d"),
                )
            else:
                frame = self.ak.stock_zh_a_daily(
                    symbol=self._sina_symbol(symbol, exchange),
                    start_date=start.strftime("%Y%m%d"),
                    end_date=end.strftime("%Y%m%d"),
                    adjust=self.adjust,
                )
        return sorted(
            [
                _bar_from_row(row, symbol, exchange, self.gateway_name)
                for row in _records(frame)
            ],
            key=lambda item: item.datetime,
        )

    @contextmanager
    def _requests_timeout(self) -> Iterator[None]:
        """Apply the legacy timeout to AKShare endpoints that omit the argument."""

        if self.timeout is None:
            yield
            return
        with self._requests_patch_lock:
            original_get = requests.get

            def wrapped_get(*args: Any, **kwargs: Any) -> Any:
                kwargs.setdefault("timeout", self.timeout)
                return original_get(*args, **kwargs)

            requests.get = wrapped_get
            try:
                yield
            finally:
                requests.get = original_get

    def suspended_reason(
        self,
        symbol: str,
        exchange: Exchange,
        target_trade_date: date,
    ) -> str | None:
        """Detect the legacy zero-volume suspension pattern from Sina."""

        response = requests.get(
            f"https://hq.sinajs.cn/list={self._sina_symbol(symbol, exchange)}",
            timeout=self.timeout,
            headers={"Referer": "https://finance.sina.com.cn"},
        )
        text = response.text.strip()
        if '"' not in text:
            return None
        fields = text.split('"', 1)[1].rsplit('"', 1)[0].split(",")
        if len(fields) < 32 or not fields[30].strip():
            return None
        trade_date = datetime.strptime(fields[30].strip(), "%Y-%m-%d").date()
        if trade_date != target_trade_date:
            return None
        price = _float_or_zero(fields[3])
        previous_close = _float_or_zero(fields[2])
        no_trading = (
            price > 0
            and price == previous_close
            and _float_or_zero(fields[1]) == 0
            and _float_or_zero(fields[4]) == 0
            and _float_or_zero(fields[5]) == 0
            and _float_or_zero(fields[8]) == 0
            and _float_or_zero(fields[9]) == 0
        )
        if not no_trading:
            return None
        return (
            f"sina realtime shows no trading on {target_trade_date.isoformat()} "
            f"price={price:.3f} previous_close={previous_close:.3f}"
        )

    def get_tick(
        self,
        symbol: str,
        exchange: Exchange,
        at: datetime | None = None,
    ) -> TickData:
        failures: list[str] = []
        loaders = (
            ("stock_zh_a_spot_em", self._quote_from_spot_em),
            ("stock_zh_a_minute", self._quote_from_sina_minute),
            ("stock_zh_a_spot", self._quote_from_sina_spot),
            ("stock_zh_a_tick_tx_js", self._quote_from_tx_tick),
            ("stock_individual_spot_xq", self._quote_from_xueqiu_spot),
        )
        for source, loader in loaders:
            try:
                tick = loader(symbol, exchange, at)
                logging.info(
                    "[quote_fallback] source=%s symbol=%s succeeded", source, symbol
                )
                return tick
            except Exception as exc:
                message = f"{source}: {type(exc).__name__}: {exc}"
                failures.append(message)
                logging.warning(
                    "[quote_fallback] symbol=%s failed: %s", symbol, message
                )
        raise RuntimeError(
            f"All AKShare quote sources failed for {symbol}: " + " | ".join(failures)
        )

    def _make_tick(
        self,
        symbol: str,
        exchange: Exchange,
        at: datetime | None,
        *,
        price: object,
        open_price: object = 0,
        high_price: object = 0,
        low_price: object = 0,
        volume: object = 0,
        turnover: object = 0,
    ) -> TickData:
        return TickData(
            symbol=symbol,
            exchange=exchange,
            datetime=_parse_datetime(at),
            last_price=_float(price),
            open_price=_float_or_zero(open_price),
            high_price=_float_or_zero(high_price),
            low_price=_float_or_zero(low_price),
            volume=_float_or_zero(volume),
            turnover=_float_or_zero(turnover),
            gateway_name=self.gateway_name,
        )

    def _row_by_symbol(self, frame: Any, symbol: str) -> dict[str, Any] | None:
        for row in _records(frame):
            raw = str(_value(row, "代码", "symbol", "f57", "f12", default=""))
            if raw.lower().startswith(("sh", "sz", "bj")):
                raw = raw[2:]
            if raw == symbol:
                return row
        return None

    def _quote_from_spot_em(
        self, symbol: str, exchange: Exchange, at: datetime | None
    ) -> TickData:
        row = self._row_by_symbol(self.ak.stock_zh_a_spot_em(), symbol)
        if not row:
            raise ValueError("symbol absent")
        price = _value(row, "最新价", "price", "f43")
        open_price = _value(row, "今开", "open", "f46", default=0)
        high = _value(row, "最高", "high", "f44", default=0)
        low = _value(row, "最低", "low", "f45", default=0)
        if "f43" in row and "最新价" not in row and "price" not in row:
            price = _float(price) / 100
            open_price = _float(open_price) / 100
            high = _float(high) / 100
            low = _float(low) / 100
        return self._make_tick(
            symbol,
            exchange,
            at,
            price=price,
            open_price=open_price,
            high_price=high,
            low_price=low,
            volume=_value(row, "成交量", "volume", "f47", default=0),
            turnover=_value(row, "成交额", "amount", "f48", default=0),
        )

    def _quote_from_sina_minute(
        self, symbol: str, exchange: Exchange, at: datetime | None
    ) -> TickData:
        rows = _records(
            self.ak.stock_zh_a_minute(
                symbol=self._sina_symbol(symbol, exchange), period="1", adjust=""
            )
        )
        if not rows:
            raise ValueError("no minute rows")
        row = rows[-1]
        timestamp = at or _parse_datetime(_value(row, "day", "datetime", "time"))
        return self._make_tick(
            symbol,
            exchange,
            timestamp,
            price=_value(row, "close", "收盘"),
            open_price=_value(row, "open", "开盘", default=0),
            high_price=_value(row, "high", "最高", default=0),
            low_price=_value(row, "low", "最低", default=0),
            volume=_value(row, "volume", "成交量", default=0),
        )

    def _quote_from_sina_spot(
        self, symbol: str, exchange: Exchange, at: datetime | None
    ) -> TickData:
        row = self._row_by_symbol(self.ak.stock_zh_a_spot(), symbol)
        if not row:
            raise ValueError("symbol absent")
        return self._make_tick(
            symbol,
            exchange,
            at,
            price=_value(row, "最新价", "price", "trade"),
            open_price=_value(row, "今开", "open", default=0),
            high_price=_value(row, "最高", "high", default=0),
            low_price=_value(row, "最低", "low", default=0),
            volume=_value(row, "成交量", "volume", default=0),
        )

    def _quote_from_tx_tick(
        self, symbol: str, exchange: Exchange, at: datetime | None
    ) -> TickData:
        rows = _records(
            self.ak.stock_zh_a_tick_tx_js(symbol=self._sina_symbol(symbol, exchange))
        )
        if not rows:
            raise ValueError("no tick rows")
        row = rows[-1]
        return self._make_tick(
            symbol,
            exchange,
            at,
            price=_value(row, "成交价格", "price"),
            volume=_value(row, "成交量", "volume", default=0),
        )

    def _quote_from_xueqiu_spot(
        self, symbol: str, exchange: Exchange, at: datetime | None
    ) -> TickData:
        frame = self.ak.stock_individual_spot_xq(
            symbol=self._xueqiu_symbol(symbol, exchange), timeout=self.timeout
        )
        values: dict[str, Any] = {}
        for row in _records(frame):
            key = _value(row, "item", "项目")
            if key is not None:
                values[str(key)] = _value(row, "value", "值")
        if not values:
            raise ValueError("no item/value rows")
        return self._make_tick(
            symbol,
            exchange,
            at,
            price=_value(values, "现价", "鐜颁环", "current", "price"),
            open_price=_value(values, "今开", "浠婂紑", "open", default=0),
            high_price=_value(values, "最高", "鏈€楂?", "high", default=0),
            low_price=_value(values, "最低", "鏈€浣?", "low", default=0),
            volume=_value(values, "成交量", "鎴愪氦閲?", "volume", default=0),
        )

    @staticmethod
    def _sina_symbol(symbol: str, exchange: Exchange) -> str:
        prefix = {Exchange.SSE: "sh", Exchange.SZSE: "sz", Exchange.BSE: "bj"}[exchange]
        return f"{prefix}{symbol}"

    @staticmethod
    def _xueqiu_symbol(symbol: str, exchange: Exchange) -> str:
        prefix = {Exchange.SSE: "SH", Exchange.SZSE: "SZ", Exchange.BSE: "BJ"}[exchange]
        return f"{prefix}{symbol}"


class EastmoneyMarketDataProvider:
    """Direct Eastmoney REST fallback for daily bars and snapshots."""

    def __init__(
        self,
        lookback_days: int = 500,
        adjust: str = "qfq",
        session: Any | None = None,
        retries: int = 3,
        retry_sleep_seconds: float = 1,
        gateway_name: str = MARKET_GATEWAY_NAME,
    ) -> None:
        self.session = session or requests.Session()
        self.lookback_days = lookback_days
        self.adjust = adjust
        self.retries = retries
        self.retry_sleep_seconds = retry_sleep_seconds
        self.gateway_name = gateway_name
        self.headers = {"User-Agent": "Mozilla/5.0"}

    def load_bars(
        self,
        symbol: str,
        exchange: Exchange,
        start: date,
        end: date,
    ) -> list[BarData]:
        payload = self._get_json(
            "https://push2his.eastmoney.com/api/qt/stock/kline/get",
            {
                "secid": self._secid(symbol, exchange),
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f116",
                "ut": "7eea3edcaed734bea9cbfc24409ed989",
                "klt": "101",
                "fqt": {"none": "0", "qfq": "1", "hfq": "2"}.get(self.adjust, "1"),
                "beg": start.strftime("%Y%m%d"),
                "end": end.strftime("%Y%m%d"),
            },
        )
        bars: list[BarData] = []
        for item in (payload.get("data") or {}).get("klines") or []:
            fields = str(item).split(",")
            if len(fields) < 7:
                continue
            bars.append(
                daily_bar(
                    symbol=symbol,
                    exchange=exchange,
                    trade_date=_parse_date(fields[0]),
                    open_price=float(fields[1]),
                    close_price=float(fields[2]),
                    high_price=float(fields[3]),
                    low_price=float(fields[4]),
                    volume=float(fields[5]) * 100,
                    turnover=float(fields[6]),
                    gateway_name=self.gateway_name,
                )
            )
        return bars

    def get_tick(
        self,
        symbol: str,
        exchange: Exchange,
        at: datetime | None = None,
    ) -> TickData:
        payload = self._get_json(
            "https://82.push2.eastmoney.com/api/qt/ulist.np/get",
            {
                "secids": self._secid(symbol, exchange),
                "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                "fltt": "2",
                "invt": "2",
                "fields": "f12,f14,f2,f5,f6,f15,f16,f17,f18",
            },
        )
        data = payload.get("data") or {}
        diff = data.get("diff")
        row = diff[0] if isinstance(diff, list) and diff else data
        if not row:
            raise ValueError(f"No Eastmoney quote found for {symbol}")

        def price(name: str) -> float:
            raw = row.get(name)
            if raw in {None, "-"}:
                return 0
            return float(raw)

        return TickData(
            symbol=symbol,
            exchange=exchange,
            datetime=_parse_datetime(at),
            name=str(row.get("f14") or ""),
            last_price=price("f2"),
            volume=_float_or_zero(row.get("f5")),
            turnover=_float_or_zero(row.get("f6")),
            high_price=price("f15"),
            low_price=price("f16"),
            open_price=price("f17"),
            pre_close=price("f18"),
            gateway_name=self.gateway_name,
        )

    def _get_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                response = self.session.get(
                    url, params=params, timeout=20, headers=self.headers
                )
                response.raise_for_status()
                payload = cast(dict[str, Any], response.json())
                if payload.get("rc") not in {0, None}:
                    raise ValueError(f"Eastmoney returned rc={payload.get('rc')}")
                return payload
            except Exception as exc:
                last_error = exc
                if attempt + 1 < self.retries:
                    time_module.sleep(self.retry_sleep_seconds)
        raise RuntimeError(f"Eastmoney request failed: {last_error}") from last_error

    @staticmethod
    def _secid(symbol: str, exchange: Exchange) -> str:
        return f"{1 if exchange == Exchange.SSE else 0}.{symbol}"


class FallbackMarketDataProvider:
    """Fall back only when the primary errors or returns no history."""

    def __init__(
        self, primary: MarketDataProvider, fallback: MarketDataProvider | None
    ) -> None:
        self.primary = primary
        self.fallback = fallback

    def load_bars(
        self,
        symbol: str,
        exchange: Exchange,
        start: date,
        end: date,
    ) -> list[BarData]:
        try:
            bars = self.primary.load_bars(symbol, exchange, start, end)
            if bars or self.fallback is None:
                return bars
        except Exception:
            if self.fallback is None:
                raise
        return self.fallback.load_bars(symbol, exchange, start, end)

    def get_tick(
        self,
        symbol: str,
        exchange: Exchange,
        at: datetime | None = None,
    ) -> TickData:
        try:
            return self.primary.get_tick(symbol, exchange, at)
        except Exception:
            if self.fallback is None:
                raise
            return self.fallback.get_tick(symbol, exchange, at)

    def suspended_reason(
        self,
        symbol: str,
        exchange: Exchange,
        target_trade_date: date,
    ) -> str | None:
        for provider in (self.primary, self.fallback):
            detector = getattr(provider, "suspended_reason", None)
            if detector is None:
                continue
            try:
                reason = detector(symbol, exchange, target_trade_date)
                if reason:
                    return str(reason)
            except Exception:
                continue
        return None


class SplitMarketDataProvider:
    """Use independent providers for daily history and real-time quotes."""

    def __init__(self, history: MarketDataProvider, quote: MarketDataProvider) -> None:
        self.history = history
        self.quote = quote

    def load_bars(
        self,
        symbol: str,
        exchange: Exchange,
        start: date,
        end: date,
    ) -> list[BarData]:
        return self.history.load_bars(symbol, exchange, start, end)

    def get_tick(
        self,
        symbol: str,
        exchange: Exchange,
        at: datetime | None = None,
    ) -> TickData:
        return self.quote.get_tick(symbol, exchange, at)

    def suspended_reason(
        self,
        symbol: str,
        exchange: Exchange,
        target_trade_date: date,
    ) -> str | None:
        detector = getattr(self.history, "suspended_reason", None)
        if detector is None:
            return None
        reason = detector(symbol, exchange, target_trade_date)
        return str(reason) if reason else None


class CsvUniverseProvider:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load_universe(self) -> list[UniverseData]:
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8-sig", newline="") as stream:
            return [
                self._convert(row)
                for row in csv.DictReader(stream)
                if row.get("symbol")
            ]

    @staticmethod
    def _convert(row: dict[str, str]) -> UniverseData:
        symbol, exchange = split_symbol(row["symbol"])
        updated = row.get("updated_at") or ""
        return UniverseData(
            symbol=symbol,
            exchange=exchange,
            name=row.get("name", ""),
            market_cap=parse_market_cap(row.get("market_cap")),
            status=row.get("status", ""),
            updated_at=_parse_date(updated) if updated else None,
        )


class AkshareUniverseProvider:
    def __init__(
        self, ak_client: Any | None = None, enrich_market_cap: bool = True
    ) -> None:
        if ak_client is None:
            try:
                import akshare as akshare_module
            except ImportError as exc:
                raise RuntimeError(
                    "Install akshare before using the AKShare provider"
                ) from exc
            ak_client = akshare_module
        self.ak: Any = ak_client
        self.enrich_market_cap = enrich_market_cap

    def load_universe(self) -> list[UniverseData]:
        spot: dict[str, dict[str, Any]] = {}
        if self.enrich_market_cap:
            try:
                spot = {
                    str(_value(row, "代码", "symbol", "f12", "f57")): row
                    for row in _records(self.ak.stock_zh_a_spot_em())
                }
            except Exception:
                pass
        records: list[UniverseData] = []
        for row in _records(self.ak.stock_info_a_code_name()):
            code = str(_value(row, "code", "代码", default=""))
            if not code:
                continue
            symbol, exchange = split_symbol(code)
            extra = spot.get(code, {})
            records.append(
                UniverseData(
                    symbol=symbol,
                    exchange=exchange,
                    name=str(_value(row, "name", "名称", default="")),
                    market_cap=parse_market_cap(
                        _value(extra, "总市值", "market_cap", "f20", default=0)
                    ),
                    updated_at=date.today(),
                )
            )
        return records


class EastmoneyUniverseProvider:
    def __init__(
        self,
        session: Any | None = None,
        retries: int = 3,
        retry_sleep_seconds: float = 1,
        page_size: int = 100,
    ) -> None:
        self.session = session or requests.Session()
        self.retries = retries
        self.retry_sleep_seconds = retry_sleep_seconds
        self.page_size = page_size
        self.headers = {
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://quote.eastmoney.com/",
        }

    def load_universe(self) -> list[UniverseData]:
        result: list[UniverseData] = []
        page = 1
        while True:
            payload = self._get_json(
                "https://82.push2.eastmoney.com/api/qt/clist/get",
                {
                    "pn": page,
                    "pz": self.page_size,
                    "po": 1,
                    "np": 1,
                    "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                    "fltt": 2,
                    "invt": 2,
                    "fid": "f12",
                    "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
                    "fields": "f12,f13,f14,f20",
                },
            )
            data = payload.get("data") or {}
            rows = data.get("diff") or []
            if not rows:
                break
            for row in rows:
                code = str(row.get("f12") or "")
                if not code:
                    continue
                _, exchange = split_symbol(code)
                result.append(
                    UniverseData(
                        symbol=code,
                        exchange=exchange,
                        name=str(row.get("f14") or ""),
                        market_cap=parse_market_cap(row.get("f20")),
                        updated_at=date.today(),
                    )
                )
            if len(result) >= int(data.get("total") or 0):
                break
            page += 1
        return result

    def load_market_caps(self, records: list[UniverseData]) -> list[UniverseData]:
        if not records:
            return []
        payload = self._get_json(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            {
                "fltt": 2,
                "invt": 2,
                "fields": "f12,f13,f14,f20,f21",
                "secids": ",".join(
                    f"{1 if item.exchange == Exchange.SSE else 0}.{item.symbol}"
                    for item in records
                ),
            },
        )
        source = {item.symbol: item for item in records}
        result: list[UniverseData] = []
        for row in (payload.get("data") or {}).get("diff") or []:
            code = str(row.get("f12") or "")
            current = source.get(code)
            if not current:
                continue
            result.append(
                UniverseData(
                    symbol=current.symbol,
                    exchange=current.exchange,
                    name=str(row.get("f14") or current.name),
                    market_cap=parse_market_cap(row.get("f20")),
                    status=current.status,
                    updated_at=date.today(),
                )
            )
        return result

    def _get_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                response = self.session.get(
                    url, params=params, timeout=20, headers=self.headers
                )
                response.raise_for_status()
                payload = cast(dict[str, Any], response.json())
                if payload.get("rc") not in {0, None}:
                    raise ValueError(
                        f"Eastmoney universe returned rc={payload.get('rc')}"
                    )
                return payload
            except Exception as exc:
                last_error = exc
                if attempt + 1 < self.retries:
                    time_module.sleep(self.retry_sleep_seconds)
        raise RuntimeError(
            f"Eastmoney universe request failed: {last_error}"
        ) from last_error


class TencentMarketCapProvider:
    """Tencent is retained as the market-cap fallback used by the legacy job."""

    def __init__(self, session: Any | None = None, retries: int = 3) -> None:
        self.session = session or requests.Session()
        self.retries = retries
        self.headers = {"User-Agent": "Mozilla/5.0"}

    def load_universe(self) -> list[UniverseData]:
        raise NotImplementedError("Tencent only supplies market-cap refresh")

    def load_market_caps(self, records: list[UniverseData]) -> list[UniverseData]:
        if not records:
            return []
        query = ",".join(self._q_symbol(item) for item in records)
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                response = self.session.get(
                    f"https://qt.gtimg.cn/q={query}", timeout=20, headers=self.headers
                )
                response.raise_for_status()
                text = response.text
                break
            except Exception as exc:
                last_error = exc
                if attempt + 1 == self.retries:
                    raise RuntimeError(
                        f"Tencent market-cap request failed: {exc}"
                    ) from exc
        else:
            raise RuntimeError(f"Tencent market-cap request failed: {last_error}")
        source = {self._q_symbol(item): item for item in records}
        result: list[UniverseData] = []
        for part in text.split(";"):
            if "=" not in part:
                continue
            variable, raw = part.split("=", 1)
            current = source.get(variable.replace("v_", "").strip())
            fields = raw.strip().strip('"').split("~")
            if current is None or len(fields) <= 45:
                continue
            cap = parse_market_cap(fields[45]) * 100_000_000
            if cap <= 0:
                continue
            result.append(
                UniverseData(
                    symbol=current.symbol,
                    exchange=current.exchange,
                    name=fields[1] if len(fields) > 1 else current.name,
                    market_cap=cap,
                    status=current.status,
                    updated_at=date.today(),
                )
            )
        return result

    @staticmethod
    def _q_symbol(item: UniverseData) -> str:
        prefix = {Exchange.SSE: "sh", Exchange.SZSE: "sz", Exchange.BSE: "bj"}[
            item.exchange
        ]
        return f"{prefix}{item.symbol}"


class FallbackUniverseProvider:
    def __init__(
        self, primary: UniverseProvider, fallback: UniverseProvider | None
    ) -> None:
        self.primary = primary
        self.fallback = fallback

    def load_universe(self) -> list[UniverseData]:
        try:
            records = self.primary.load_universe()
            if records or self.fallback is None:
                return records
        except Exception:
            if self.fallback is None:
                raise
        return self.fallback.load_universe()

    def load_market_caps(self, records: list[UniverseData]) -> list[UniverseData]:
        primary_loader = getattr(self.primary, "load_market_caps", None)
        fallback_loader = getattr(self.fallback, "load_market_caps", None)
        primary_rows: list[UniverseData] = []
        if primary_loader:
            try:
                primary_rows = primary_loader(records)
            except Exception:
                if not fallback_loader:
                    raise
        found = {item.vt_symbol for item in primary_rows if item.market_cap > 0}
        missing = [item for item in records if item.vt_symbol not in found]
        if missing and fallback_loader:
            primary_rows.extend(fallback_loader(missing))
        return primary_rows


class SplitUniverseProvider:
    """Use separate sources for the security list and market capitalization."""

    def __init__(
        self,
        universe: UniverseProvider,
        market_cap: FallbackUniverseProvider,
    ) -> None:
        self.universe = universe
        self.market_cap = market_cap

    def load_universe(self) -> list[UniverseData]:
        return self.universe.load_universe()

    def load_market_caps(self, records: list[UniverseData]) -> list[UniverseData]:
        return self.market_cap.load_market_caps(records)


def build_market_provider(settings: dict[str, Any]) -> MarketDataProvider:
    """Build the configured split history/quote chain."""

    market = settings.get("market_data", settings)

    def make(name: str) -> MarketDataProvider:
        lookback_days = int(market.get("lookback_days", 500))
        adjust = str(market.get("adjust", "qfq"))
        if name == "akshare":
            return AkshareMarketDataProvider(
                lookback_days=lookback_days,
                adjust=adjust,
                timeout=market.get("timeout", 30),
                history_source=str(market.get("history_source", "auto")),
            )
        if name == "eastmoney":
            return EastmoneyMarketDataProvider(
                lookback_days=lookback_days,
                adjust=adjust,
            )
        if name == "csv":
            return CsvMarketDataProvider(str(market.get("daily_csv_path", "")))
        if name in {"offline", "offline_csv"}:
            return OfflineCsvMarketDataProvider(str(market.get("offline_root", "")))
        raise ValueError(f"Unsupported A-share market provider: {name}")

    history = make(str(market.get("history_provider", "akshare")))
    quote = make(str(market.get("quote_provider", "akshare")))
    fallback_name = str(market.get("fallback_provider", "") or "")
    fallback = make(fallback_name) if fallback_name else None
    return SplitMarketDataProvider(
        history=FallbackMarketDataProvider(history, fallback),
        quote=FallbackMarketDataProvider(quote, fallback),
    )


def build_universe_provider(settings: dict[str, Any]) -> UniverseProvider:
    universe = settings.get("universe", settings)

    def make(name: str) -> UniverseProvider:
        if name == "akshare":
            return AkshareUniverseProvider()
        if name == "eastmoney":
            return EastmoneyUniverseProvider(
                page_size=int(universe.get("page_size", 100))
            )
        if name == "tencent":
            return TencentMarketCapProvider()
        if name in {"csv", "offline"}:
            path = universe.get("csv_path") or universe.get("offline_root") or ""
            path = Path(str(path))
            if path.is_dir() or not path.suffix:
                path = path.joinpath("stock_universe.csv")
            return CsvUniverseProvider(path)
        raise ValueError(f"Unsupported A-share universe provider: {name}")

    list_provider = make(str(universe.get("provider", "akshare")))
    market_cap_provider = make(str(universe.get("market_cap_provider", "eastmoney")))
    fallback_name = str(universe.get("fallback_provider", "") or "")
    fallback = make(fallback_name) if fallback_name else None
    return SplitUniverseProvider(
        list_provider,
        FallbackUniverseProvider(market_cap_provider, fallback),
    )
