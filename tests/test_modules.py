import csv
import json
import shutil
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TMP_ROOT = Path(__file__).resolve().parents[1] / "test_tmp"
TMP_ROOT.mkdir(exist_ok=True)

from candidate_pool import CandidatePoolRepository
from market_data import (
    AkshareMarketDataProvider,
    CsvMarketDataProvider,
    EastmoneyMarketDataProvider,
    FallbackMarketDataProvider,
    SplitMarketDataProvider,
)
from main import apply_env_overrides, load_dotenv
from models import Bar, Position, Quote, Signal, StockCandidate
from notifier import EmailNotificationService, EmailNotifier, EmailSender, SelectionReport
from offline_data import OfflineDataStore, OfflineDataSync, OfflineMarketDataProvider
from portfolio import PortfolioRepository
from position_sizing import AtrPositionSizer
from runner import Runner
from run_weekly_update import (
    _effective_bar_timeout_seconds,
    _offline_bar_validation_issues,
    _resolve_expected_trade_dates,
    _sync_weekly_bars,
    run_weekly_update,
)
from selector_factory import SelectorConfigError, build_inline_selector_settings, build_selector_from_settings
from service import ScheduledService, TradingSession, WeeklySelectionJob, build_weekly_update_args
from signal_store import SignalStore
from stock_selector import CsvStockSelector, MovingAverageGuardRuleBasedStockSelector, RuleBasedStockSelector
from strategy import TurtleStrategyEngine
from trade_gateway import AlertTradeGateway
from universe_provider import (
    AkshareStockUniverseProvider,
    EastmoneyStockUniverseProvider,
    FallbackStockUniverseProvider,
    TencentStockUniverseProvider,
)
from web_app import TrackedSymbolsService, resolve_static_file, resolve_static_root


class FakeEmailSender(EmailSender):
    def __init__(self):
        self.messages = []

    def send(self, subject: str, body: str) -> None:
        self.messages.append((subject, body))


class FakeNotificationService:
    def __init__(self):
        self.selection_reports = []

    def send_selection_report(self, report: SelectionReport) -> None:
        self.selection_reports.append(report)


class FakeSelector:
    def __init__(self, candidates):
        self.candidates = candidates

    def select(self, as_of: date):
        return self.candidates


class FakeMarketData:
    def __init__(self, bars, quotes):
        self.bars = bars
        self.quotes = quotes
        self.index = 0

    def load_daily_bars(self, symbol: str, end_date: date | None = None):
        return self.bars

    def get_quote(self, symbol: str, at: datetime | None = None):
        quote = self.quotes[min(self.index, len(self.quotes) - 1)]
        self.index += 1
        return quote


class FakeUniverseProvider:
    def load_universe(self):
        return [
            {
                "symbol": "000001.SZ",
                "name": "Normal",
                "exchange": "SZ",
                "market_cap": "30000000000",
                "status": "",
            }
        ]


class FakeMarketCapUniverseProvider:
    def load_universe(self):
        return [
            {
                "symbol": "000001.SZ",
                "name": "Normal",
                "exchange": "SZ",
                "market_cap": "33000000000",
                "status": "",
            }
        ]

    def load_market_cap(self, symbol):
        return self.load_market_caps([symbol])[0]

    def load_market_caps(self, symbols):
        return [
            {
                "symbol": symbol,
                "name": "Normal",
                "exchange": symbol.split(".")[-1],
                "market_cap": "33000000000",
                "status": "",
            }
            for symbol in symbols
        ]


class FakeSingleMarketCapProvider:
    def __init__(self):
        self.calls = []

    def load_universe(self):
        return []

    def load_market_cap(self, symbol):
        self.calls.append(symbol)
        return {
            "symbol": symbol,
            "name": "",
            "exchange": symbol.split(".")[-1],
            "market_cap": "33000000000",
            "status": "",
        }


class CountingMarketCapProvider(FakeMarketCapUniverseProvider):
    def __init__(self):
        self.calls = []

    def load_market_caps(self, symbols):
        self.calls.append(list(symbols))
        return super().load_market_caps(symbols)


class MapMarketData:
    def __init__(self, bars_by_symbol):
        self.bars_by_symbol = bars_by_symbol

    def load_daily_bars(self, symbol: str, end_date: date | None = None):
        return self.bars_by_symbol.get(symbol, [])

    def get_quote(self, symbol: str, at: datetime | None = None):
        bar = self.bars_by_symbol[symbol][-1]
        return Quote(symbol, at or datetime.combine(bar.trade_date, datetime.min.time()), bar.close)


class CountingMarketData:
    def __init__(self, bars_by_symbol):
        self.bars_by_symbol = bars_by_symbol
        self.calls = []

    def load_daily_bars(self, symbol: str, end_date: date | None = None):
        self.calls.append(symbol)
        return self.bars_by_symbol.get(symbol, [])

    def get_quote(self, symbol: str, at: datetime | None = None):
        raise NotImplementedError


class FakeFrame:
    def __init__(self, records):
        self.records = records

    def to_dict(self, orient):
        self.orient = orient
        return self.records


class FailingProvider:
    def load_universe(self):
        raise RuntimeError("primary failed")

    def load_daily_bars(self, symbol: str, end_date: date | None = None):
        raise RuntimeError("primary failed")

    def get_quote(self, symbol: str, at: datetime | None = None):
        raise RuntimeError("primary failed")


class FakeAkshareClient:
    def stock_info_a_code_name(self):
        return FakeFrame(
            [
                {"code": "000001", "name": "Ping An"},
                {"code": "430001", "name": "Beijing"},
            ]
        )

    def stock_zh_a_hist(self, symbol, period, start_date, end_date, adjust, timeout=None):
        self.hist_args = {
            "symbol": symbol,
            "period": period,
            "start_date": start_date,
            "end_date": end_date,
            "adjust": adjust,
        }
        return FakeFrame(
            [
                {
                    "日期": "2026-01-02",
                    "开盘": 9.0,
                    "最高": 10.0,
                    "最低": 8.0,
                    "收盘": 9.5,
                    "成交量": 100,
                    "成交额": 950000,
                }
            ]
        )


class FakeAkshareNoSpotClient(FakeAkshareClient):
    def stock_zh_a_spot_em(self):
        raise RuntimeError("spot unavailable")


class FakeAkshareHistFailDailyOkClient(FakeAkshareClient):
    def stock_zh_a_hist(self, symbol, period, start_date, end_date, adjust, timeout=None):
        raise RuntimeError("hist unavailable")

    def stock_zh_a_daily(self, symbol, start_date, end_date, adjust):
        self.daily_args = {
            "symbol": symbol,
            "start_date": start_date,
            "end_date": end_date,
            "adjust": adjust,
        }
        return FakeFrame(
            [
                {
                    "date": "2026-01-02",
                    "open": 9.0,
                    "high": 10.0,
                    "low": 8.0,
                    "close": 9.5,
                    "volume": 100,
                    "amount": 950000,
                }
            ]
        )


class FakeAkshareDailyTimeoutClient(FakeAkshareClient):
    def stock_zh_a_hist(self, symbol, period, start_date, end_date, adjust, timeout=None):
        raise RuntimeError("hist unavailable")

    def stock_zh_a_daily(self, symbol, start_date, end_date, adjust):
        import requests

        requests.get("https://unit.test/akshare-daily")
        return FakeFrame(
            [
                {
                    "date": "2026-01-02",
                    "open": 9.0,
                    "high": 10.0,
                    "low": 8.0,
                    "close": 9.5,
                    "volume": 100,
                    "amount": 950000,
                }
            ]
        )


class FakeAkshareCdrClient(FakeAkshareClient):
    def __init__(self):
        self.calls = []

    def stock_zh_a_daily(self, symbol, start_date, end_date, adjust):
        self.calls.append(("daily", symbol, start_date, end_date, adjust))
        raise RuntimeError("ordinary daily should not be used for CDR")

    def stock_zh_a_cdr_daily(self, symbol, start_date, end_date):
        self.calls.append(("cdr", symbol, start_date, end_date))
        return FakeFrame(
            [
                {
                    "date": "2026-07-02",
                    "open": 38.99,
                    "high": 39.39,
                    "low": 38.12,
                    "close": 38.50,
                    "volume": 15548912,
                    "amount": 603556077,
                },
                {
                    "date": "2026-07-03",
                    "open": 38.30,
                    "high": 39.70,
                    "low": 38.08,
                    "close": 39.43,
                    "volume": 14453309,
                    "amount": 564644232,
                },
            ]
        )


class SuspendedMarketData:
    def load_daily_bars(self, symbol: str, end_date: date | None = None):
        return []

    def suspended_reason(self, symbol: str, target_trade_date: date) -> str | None:
        return f"sina realtime shows no trading on {target_trade_date.isoformat()}"


class FakeAkshareQuoteFallbackClient(FakeAkshareClient):
    def __init__(self, successful_source=None):
        self.successful_source = successful_source
        self.calls = []

    def _maybe_fail(self, source):
        self.calls.append(source)
        if self.successful_source != source:
            raise RuntimeError(f"{source} unavailable")

    def stock_zh_a_spot_em(self):
        self._maybe_fail("stock_zh_a_spot_em")
        return FakeFrame(
            [
                {
                    "代码": "000001",
                    "名称": "Ping An",
                    "最新价": 10.1,
                    "今开": 9.9,
                    "最高": 10.2,
                    "最低": 9.8,
                    "成交量": 200,
                }
            ]
        )

    def stock_zh_a_minute(self, symbol, period, adjust):
        self._maybe_fail("stock_zh_a_minute")
        self.minute_args = {"symbol": symbol, "period": period, "adjust": adjust}
        return FakeFrame(
            [
                {
                    "day": "2026-01-02 10:01:00",
                    "open": 10.0,
                    "high": 10.5,
                    "low": 9.9,
                    "close": 10.4,
                    "volume": 300,
                }
            ]
        )

    def stock_zh_a_spot(self):
        self._maybe_fail("stock_zh_a_spot")
        return FakeFrame(
            [
                {
                    "代码": "sz000001",
                    "名称": "Ping An",
                    "最新价": 10.3,
                    "今开": 10.0,
                    "最高": 10.6,
                    "最低": 9.9,
                    "成交量": 400,
                }
            ]
        )

    def stock_zh_a_tick_tx_js(self, symbol):
        self._maybe_fail("stock_zh_a_tick_tx_js")
        self.tick_args = {"symbol": symbol}
        return FakeFrame(
            [
                {
                    "成交时间": "10:02:00",
                    "成交价格": 10.2,
                    "成交量": 500,
                }
            ]
        )

    def stock_individual_spot_xq(self, symbol, timeout=None):
        self._maybe_fail("stock_individual_spot_xq")
        self.xq_args = {"symbol": symbol, "timeout": timeout}
        return FakeFrame(
            [
                {"item": "现价", "value": 10.6},
                {"item": "今开", "value": 10.0},
                {"item": "最高", "value": 10.7},
                {"item": "最低", "value": 9.9},
                {"item": "成交量", "value": 600},
            ]
        )


def _fake_akshare_spot_em(self):
    return FakeFrame(
        [
            {
                "symbol": "000001",
                "name": "Ping An",
                "price": 10.1,
                "open": 9.9,
                "high": 10.2,
                "low": 9.8,
                "volume": 200,
                "market_cap": 30000000000,
            },
            {
                "symbol": "430001",
                "name": "Beijing",
                "price": 5.0,
                "open": 5.0,
                "high": 5.1,
                "low": 4.9,
                "volume": 100,
                "market_cap": 5000000000,
            },
        ]
    )


FakeAkshareClient.stock_zh_a_spot_em = _fake_akshare_spot_em


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeEastmoneySession:
    def __init__(self):
        self.calls = []

    def get(self, url, params, timeout, headers):
        self.calls.append({"url": url, "params": params, "timeout": timeout, "headers": headers})
        if "kline" in url:
            return FakeResponse(
                {
                    "rc": 0,
                    "data": {
                        "klines": [
                            "2026-01-02,9.00,9.50,10.00,8.00,100,950000,0,0,0,0",
                        ]
                    },
                }
            )
        return FakeResponse(
            {
                "rc": 0,
                "data": {
                    "f43": 1052,
                    "f44": 1077,
                    "f45": 1052,
                    "f46": 1074,
                    "f47": 1426893,
                    "f57": "000001",
                    "f58": "平安银行",
                },
            }
        )

    def stock_zh_a_spot_em(self):
        return FakeFrame(
            [
                {
                    "代码": "000001",
                    "名称": "Ping An",
                    "最新价": 10.1,
                    "今开": 9.9,
                    "最高": 10.2,
                    "最低": 9.8,
                    "成交量": 200,
                    "总市值": 30000000000,
                },
                {
                    "代码": "430001",
                    "名称": "Beijing",
                    "最新价": 5.0,
                    "今开": 5.0,
                    "最高": 5.1,
                    "最低": 4.9,
                    "成交量": 100,
                    "总市值": 5000000000,
                },
            ]
        )


class FakeEastmoneyUniverseSession:
    def __init__(self):
        self.calls = []

    def get(self, url, params, timeout, headers):
        self.calls.append({"url": url, "params": params, "timeout": timeout, "headers": headers})
        if "ulist" in url:
            return FakeResponse(
                {
                    "rc": 0,
                    "data": {
                        "total": 1,
                        "diff": [
                            {
                                "f12": "000001",
                                "f13": 0,
                                "f14": "Ping An",
                                "f20": 33000000000,
                                "f21": 32000000000,
                            }
                        ],
                    },
                }
            )
        page = params["pn"]
        if page == 1:
            return FakeResponse(
                {
                    "rc": 0,
                    "data": {
                        "total": 3,
                        "diff": [
                            {"f12": "000001", "f13": 0, "f14": "Ping An", "f20": 33000000000},
                            {"f12": "600000", "f13": 1, "f14": "Pufa", "f20": 42000000000},
                        ],
                    },
                }
            )
        return FakeResponse(
            {
                "rc": 0,
                "data": {
                    "total": 3,
                    "diff": [
                        {"f12": "000002", "f13": 0, "f14": "Vanke", "f20": 21000000000},
                    ],
                },
            }
        )


class FakeTencentSession:
    def __init__(self):
        self.calls = []

    def get(self, url, timeout, headers):
        self.calls.append({"url": url, "timeout": timeout, "headers": headers})
        return FakeTextResponse(
            'v_sz300009="51~安科生物~300009~7.67~7.67~7.66~190563~96337~94227~7.66~391~7.65~501~7.64~56~7.63~35~7.62~61~7.67~343~7.68~63~7.69~373~7.70~414~7.71~959~~20260622153318~0.00~0.00~7.68~7.35~7.67/190563/142533271~190563~14253~1.55~18.47~~7.68~7.35~4.30~94.36~128.14";'
            'v_bj920992="62~中科美菱~920992~12.79~12.65~12.55~14052~8165~5887~12.78~30~12.77~57~12.71~15~12.70~15~12.68~40~12.79~15~12.80~39~12.81~18~12.82~207~12.84~3~~20260622153502~0.14~1.11~12.88~12.08~12.79/14052/17473629~14052~1747.36~2.87~61.56~~12.88~12.08~6.32~6.27~12.37";'
        )


class FakeTextResponse:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        return None


class FailingMarketCapProvider:
    page_size = 2

    def load_universe(self):
        return []

    def load_market_cap(self, symbol):
        raise RuntimeError("market cap unavailable")

    def load_market_caps(self, symbols):
        raise RuntimeError("market caps unavailable")


class PartialMarketCapProvider:
    page_size = 2

    def load_universe(self):
        return []

    def load_market_caps(self, symbols):
        return [
            {
                "symbol": symbols[0],
                "name": "",
                "exchange": symbols[0].split(".")[-1],
                "market_cap": "33000000000",
                "status": "",
            }
        ]


class HyphenMarketCapProvider:
    page_size = 2

    def load_universe(self):
        return []

    def load_market_caps(self, symbols):
        return [
            {
                "symbol": symbol,
                "name": "",
                "exchange": symbol.split(".")[-1],
                "market_cap": "-",
                "status": "",
            }
            for symbol in symbols
        ]


class WeeklyArgs:
    root = ""
    output = ""
    preselection_output = ""
    lookback_days = 14
    workers = 1
    limit = 0
    failures_csv = ""
    request_delay = 0.0
    max_retries = 0
    provider = "eastmoney"
    fallback = "none"
    akshare_timeout = 30
    akshare_history_source = "auto"
    market_cap_provider = "tencent"
    market_cap_fallback = "none"
    market_cap_page_size = 100
    force_market_cap_refresh = False
    target_date = "auto"
    target_probe_symbol = "000001.SZ"
    update_scope = "selection"
    bar_worker_mode = "serial"
    bar_workers = 1
    bar_batch_size = 5
    bar_timeout_seconds = 60
    final_retry_provider = "none"
    skip_up_to_date_bars = True
    validate_offline_bars = True
    validation_window = 121
    selector_settings = {}
    selector_profile = None
    validation_lookback_days = 260
    skip_existing_market_cap = False
    skip_market_cap_refresh = False
    notify_selection = False


def make_bars(symbol="000001.SZ", count=20, high=10.0, low=8.0):
    start = date(2026, 1, 1)
    return [
        Bar(
            symbol=symbol,
            trade_date=start + timedelta(days=i),
            open=9.0,
            high=high,
            low=low,
            close=9.0,
            volume=1000000,
        )
        for i in range(count)
    ]


def make_completed_bars(symbol="000001.SZ", count=55, high=10.0, low=8.0, end=date(2026, 1, 1)):
    start = end - timedelta(days=count - 1)
    return [
        Bar(
            symbol=symbol,
            trade_date=start + timedelta(days=i),
            open=9.0,
            high=high,
            low=low,
            close=9.0,
            volume=1000000,
        )
        for i in range(count)
    ]


def make_atr_bars(symbol="000001.SZ", count=56, high=10.0, low=9.0, close=9.5, end=date(2026, 1, 1)):
    start = end - timedelta(days=count - 1)
    return [
        Bar(
            symbol=symbol,
            trade_date=start + timedelta(days=i),
            open=close,
            high=high,
            low=low,
            close=close,
            volume=1000000,
        )
        for i in range(count)
    ]


def make_selector_bars(
    symbol="000001.SZ",
    count=121,
    close=13.0,
    high=13.5,
    low=12.5,
    amount=600_000_000,
):
    start = date(2026, 1, 1)
    bars = []
    for i in range(count):
        if i < count - 50:
            base_close = 10.0
            bar_high = 10.5
            bar_low = 9.5
        elif i < count - 10:
            base_close = 12.0
            bar_high = 12.5
            bar_low = 11.8
        else:
            base_close = close
            bar_high = high
            bar_low = low
        bars.append(
            Bar(
                symbol=symbol,
                trade_date=start + timedelta(days=i),
                open=base_close,
                high=bar_high,
                low=bar_low,
                close=base_close,
                volume=1000000,
                amount=amount,
            )
        )
    return bars


def make_selector_bars_without_prior_breakout(symbol="000001.SZ", count=121):
    bars = make_selector_bars(symbol, count=count)
    anchored = []
    for index, bar in enumerate(bars):
        anchored.append(
            Bar(
                symbol=bar.symbol,
                trade_date=bar.trade_date,
                open=bar.open,
                high=14.0 if index < 66 else bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                amount=bar.amount,
            )
        )
    return anchored


def make_selector_bars_with_intraday_active_trend(symbol="000001.SZ"):
    bars = make_selector_bars_without_prior_breakout(symbol)
    trigger = bars[100]
    bars[100] = Bar(
        symbol=trigger.symbol,
        trade_date=trigger.trade_date,
        open=trigger.open,
        high=14.5,
        low=trigger.low,
        close=trigger.close,
        volume=trigger.volume,
        amount=trigger.amount,
    )
    return bars


def append_selector_bar(bars, trade_date):
    latest = bars[-1]
    return bars + [
        Bar(
            symbol=latest.symbol,
            trade_date=trade_date,
            open=latest.open,
            high=latest.high,
            low=latest.low,
            close=latest.close,
            volume=latest.volume,
            amount=latest.amount,
        )
    ]


def make_strategy_overlay_bars(symbol="000001.SZ"):
    start = date(2026, 1, 1)
    raw = [
        (10.0, 8.0),
        (10.0, 8.0),
        (10.0, 8.0),
        (11.0, 8.0),
        (10.0, 8.0),
        (10.0, 7.0),
    ]
    bars = []
    for index, (high, low) in enumerate(raw):
        bars.append(
            Bar(
                symbol=symbol,
                trade_date=start + timedelta(days=index),
                open=9.0,
                high=high,
                low=low,
                close=9.0,
                volume=1000000,
                amount=9_000_000,
            )
        )
    return bars


def make_selector_bars_after_ended_trend(symbol="000001.SZ"):
    start = date(2026, 1, 1)
    bars = []
    for index in range(180):
        if index < 60:
            close = 10.0
            high = 10.5
            low = 9.5
        elif index < 90:
            close = 12.0
            high = 12.5
            low = 11.5
        elif index == 90:
            close = 12.0
            high = 12.5
            low = 11.0
        elif index < 130:
            close = 10.0
            high = 20.0 if index in {100, 125} else 10.5
            low = 9.5
        elif index == 130:
            close = 10.0
            high = 10.5
            low = 9.0
        elif index < 170:
            close = 12.0
            high = 13.1 if index == 169 else 12.5
            low = 11.8
        else:
            close = 13.0
            high = 13.5
            low = 12.5
        bars.append(
            Bar(
                symbol=symbol,
                trade_date=start + timedelta(days=index),
                open=close,
                high=high,
                low=low,
                close=close,
                volume=1000000,
                amount=600_000_000,
            )
        )
    return bars


def case_dir(name: str) -> Path:
    path = TMP_ROOT / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


class StockSelectorTests(unittest.TestCase):
    def test_csv_selector_filters_invalid_rows(self):
        tmp = case_dir("selector")
        path = tmp / "candidates.csv"
        path.write_text(
            "symbol,name,reason,status\n"
            "000001.SZ,Ping An,manual,\n"
            ",Blank,manual,\n"
            "000002.SZ,ST Example,manual,\n"
            "000003.SZ,Normal,manual,suspended\n",
            encoding="utf-8",
        )

        result = CsvStockSelector(str(path)).select(date(2026, 1, 2))

        self.assertEqual([item.symbol for item in result], ["000001.SZ"])

    def test_csv_selector_returns_selection_details(self):
        tmp = case_dir("selector_details")
        path = tmp / "candidates.csv"
        path.write_text(
            "symbol,name,reason,status\n"
            "000001.SZ,Ping An,manual,\n",
            encoding="utf-8",
        )

        details = CsvStockSelector(str(path)).select_with_details(date(2026, 1, 2))

        self.assertEqual([item.symbol for item in details.before_trend_filter], ["000001.SZ"])
        self.assertEqual([item.symbol for item in details.selected], ["000001.SZ"])
        self.assertEqual(details.excluded_by_active_trend, [])

    def test_build_selector_from_settings_uses_active_profile(self):
        tmp = case_dir("selector_factory_csv")
        path = tmp / "candidates.csv"
        path.write_text(
            "symbol,name,reason,status\n"
            "000001.SZ,Ping An,manual,\n",
            encoding="utf-8",
        )
        settings = build_inline_selector_settings(
            "csv",
            {
                "csv_path": str(path),
            },
            profile_name="candidate_pool",
        )

        selector = build_selector_from_settings(settings)

        self.assertIsInstance(selector, CsvStockSelector)
        self.assertEqual([item.symbol for item in selector.select(date(2026, 1, 2))], ["000001.SZ"])

    def test_build_selector_from_settings_rejects_unknown_profile(self):
        settings = build_inline_selector_settings("csv", {"csv_path": "missing.csv"}, profile_name="candidate_pool")

        with self.assertRaises(SelectorConfigError):
            build_selector_from_settings(settings, profile_name="rule_based")

    def test_build_selector_from_settings_supports_rule_based_ma_guard_profile(self):
        tmp = case_dir("selector_factory_rule_based_ma_guard")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,Normal,SZ,30000000000,\n",
            encoding="utf-8",
        )
        settings = build_inline_selector_settings(
            "rule_based_ma_guard",
            {"universe_csv_path": str(universe)},
            profile_name="rule_based_ma_guard",
        )

        selector = build_selector_from_settings(
            settings,
            market_data=MapMarketData({"000001.SZ": make_selector_bars_without_prior_breakout()}),
        )

        self.assertIsInstance(selector, MovingAverageGuardRuleBasedStockSelector)

    def test_rule_based_selector_accepts_stock_matching_all_rules(self):
        tmp = case_dir("rule_selector_pass")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,Normal,SZ,30000000000,\n",
            encoding="utf-8",
        )

        selector = RuleBasedStockSelector(
            str(universe),
            MapMarketData({"000001.SZ": make_selector_bars_without_prior_breakout()}),
        )

        result = selector.select(date(2026, 5, 1))

        self.assertEqual([item.symbol for item in result], ["000001.SZ"])

    def test_rule_based_ma_guard_selector_requires_recent_lows_above_moving_averages(self):
        tmp = case_dir("rule_selector_ma_guard")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,Pass,SZ,30000000000,\n"
            "000002.SZ,Low20BreaksMa120,SZ,30000000000,\n"
            "000003.SZ,Low10BreaksMa50,SZ,30000000000,\n",
            encoding="utf-8",
        )
        low20_breaks_ma120 = make_selector_bars_without_prior_breakout("000002.SZ")
        low20_target = low20_breaks_ma120[-15]
        low20_breaks_ma120[-15] = Bar(
            symbol=low20_target.symbol,
            trade_date=low20_target.trade_date,
            open=low20_target.open,
            high=low20_target.high,
            low=10.8,
            close=low20_target.close,
            volume=low20_target.volume,
            amount=low20_target.amount,
        )
        low10_breaks_ma50 = make_selector_bars_without_prior_breakout("000003.SZ")
        low10_target = low10_breaks_ma50[-5]
        low10_breaks_ma50[-5] = Bar(
            symbol=low10_target.symbol,
            trade_date=low10_target.trade_date,
            open=low10_target.open,
            high=low10_target.high,
            low=12.1,
            close=low10_target.close,
            volume=low10_target.volume,
            amount=low10_target.amount,
        )
        selector = MovingAverageGuardRuleBasedStockSelector(
            str(universe),
            MapMarketData(
                {
                    "000001.SZ": make_selector_bars_without_prior_breakout("000001.SZ"),
                    "000002.SZ": low20_breaks_ma120,
                    "000003.SZ": low10_breaks_ma50,
                }
            ),
        )

        details = selector.select_with_details(date(2026, 5, 1))

        self.assertEqual([item.symbol for item in details.before_trend_filter], ["000001.SZ"])
        self.assertEqual([item.symbol for item in details.selected], ["000001.SZ"])
        self.assertEqual(details.selected[0].reason, "rule_based_ma_guard_turtle_universe")

    def test_rule_based_selector_accepts_120_bars_when_ma120_available(self):
        tmp = case_dir("rule_selector_120_bars")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,Normal,SZ,30000000000,\n",
            encoding="utf-8",
        )

        result = RuleBasedStockSelector(
            str(universe),
            MapMarketData({"000001.SZ": make_selector_bars_without_prior_breakout(count=120)}),
        ).select(date(2026, 5, 1))

        self.assertEqual([item.symbol for item in result], ["000001.SZ"])

    def test_rule_based_selector_rejects_119_bars(self):
        tmp = case_dir("rule_selector_119_bars")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,ShortHistory,SZ,30000000000,\n",
            encoding="utf-8",
        )

        result = RuleBasedStockSelector(
            str(universe),
            MapMarketData({"000001.SZ": make_selector_bars_without_prior_breakout(count=119)}),
        ).select(date(2026, 5, 1))

        self.assertEqual(result, [])

    def test_rule_based_selector_allows_non_contiguous_bar_dates(self):
        tmp = case_dir("rule_selector_gapped_dates")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,Gapped,SZ,30000000000,\n",
            encoding="utf-8",
        )
        bars = []
        for index, bar in enumerate(make_selector_bars_without_prior_breakout(count=120)):
            bars.append(
                Bar(
                    symbol=bar.symbol,
                    trade_date=bar.trade_date + timedelta(days=5 if index >= 60 else 0),
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=bar.volume,
                    amount=bar.amount,
                )
            )

        result = RuleBasedStockSelector(str(universe), MapMarketData({"000001.SZ": bars})).select(date(2026, 5, 1))

        self.assertEqual([item.symbol for item in result], ["000001.SZ"])

    def test_rule_based_selector_filters_static_universe_rules(self):
        tmp = case_dir("rule_selector_static_filters")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,Normal,SZ,30000000000,\n"
            "000002.SZ,ST Bad,SZ,30000000000,\n"
            "430001.BJ,Beijing,BJ,30000000000,\n"
            "000003.SZ,Small,SZ,10000000000,\n",
            encoding="utf-8",
        )
        bars = {
            "000001.SZ": make_selector_bars_without_prior_breakout("000001.SZ"),
            "000002.SZ": make_selector_bars_without_prior_breakout("000002.SZ"),
            "430001.BJ": make_selector_bars_without_prior_breakout("430001.BJ"),
            "000003.SZ": make_selector_bars_without_prior_breakout("000003.SZ"),
        }

        result = RuleBasedStockSelector(str(universe), MapMarketData(bars)).select(date(2026, 5, 1))

        self.assertEqual([item.symbol for item in result], ["000001.SZ"])

    def test_rule_based_selector_treats_hyphen_market_cap_as_zero(self):
        tmp = case_dir("rule_selector_hyphen_market_cap")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,UnknownCap,SZ,-,\n",
            encoding="utf-8",
        )

        result = RuleBasedStockSelector(
            str(universe),
            MapMarketData({"000001.SZ": make_selector_bars_without_prior_breakout("000001.SZ")}),
        ).select(date(2026, 5, 1))

        self.assertEqual(result, [])

    def test_rule_based_selector_filters_low_amount_and_price_setup(self):
        tmp = case_dir("rule_selector_dynamic_filters")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,LowAmount,SZ,30000000000,\n"
            "000002.SZ,TooHigh,SZ,30000000000,\n",
            encoding="utf-8",
        )
        too_high = make_selector_bars("000002.SZ", close=15.0, high=15.0, low=13.0)
        bars = {
            "000001.SZ": make_selector_bars("000001.SZ", amount=100_000_000),
            "000002.SZ": too_high,
        }

        result = RuleBasedStockSelector(str(universe), MapMarketData(bars)).select(date(2026, 5, 1))

        self.assertEqual(result, [])

    def test_rule_based_selector_filters_latest_intraday_high_at_previous_55_high(self):
        tmp = case_dir("rule_selector_latest_high_breakout")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,HighTouched,SZ,30000000000,\n",
            encoding="utf-8",
        )
        bars = make_selector_bars_without_prior_breakout("000001.SZ")
        latest = bars[-1]
        bars[-1] = Bar(
            symbol=latest.symbol,
            trade_date=latest.trade_date,
            open=latest.open,
            high=14.0,
            low=latest.low,
            close=latest.close,
            volume=latest.volume,
            amount=latest.amount,
        )

        result = RuleBasedStockSelector(str(universe), MapMarketData({"000001.SZ": bars})).select(date(2026, 5, 1))

        self.assertEqual(result, [])

    def test_rule_based_selector_filters_intraday_high_breakout_as_active_turtle_trend(self):
        tmp = case_dir("rule_selector_intraday_high_active_trend")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,IntradayBreakout,SZ,30000000000,\n",
            encoding="utf-8",
        )
        bars = make_selector_bars_with_intraday_active_trend("000001.SZ")

        details = RuleBasedStockSelector(str(universe), MapMarketData({"000001.SZ": bars})).select_with_details(
            date(2026, 5, 1)
        )

        self.assertEqual([item.symbol for item in details.before_trend_filter], ["000001.SZ"])
        self.assertEqual(details.selected, [])
        self.assertEqual([item.symbol for item in details.excluded_by_active_trend], ["000001.SZ"])

    def test_rule_based_selector_filters_active_turtle_trend(self):
        tmp = case_dir("rule_selector_active_trend")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,ActiveTrend,SZ,30000000000,\n",
            encoding="utf-8",
        )

        result = RuleBasedStockSelector(
            str(universe),
            MapMarketData({"000001.SZ": make_selector_bars_with_intraday_active_trend("000001.SZ")}),
        ).select(date(2026, 5, 1))

        self.assertEqual(result, [])

    def test_rule_based_selector_allows_stock_after_20_day_breakdown_ends_trend(self):
        tmp = case_dir("rule_selector_ended_trend")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,EndedTrend,SZ,30000000000,\n",
            encoding="utf-8",
        )

        result = RuleBasedStockSelector(
            str(universe),
            MapMarketData({"000001.SZ": make_selector_bars_after_ended_trend("000001.SZ")}),
        ).select(date(2026, 6, 30))

        self.assertEqual([item.symbol for item in result], ["000001.SZ"])

    def test_rule_based_selector_does_not_end_trend_on_breakout_day_low(self):
        bars = make_completed_bars(count=55, high=10.0, low=8.0)
        bars.append(
            Bar(
                symbol="000001.SZ",
                trade_date=bars[-1].trade_date + timedelta(days=1),
                open=9.0,
                high=11.0,
                low=7.0,
                close=9.0,
                volume=1000000,
            )
        )
        selector = RuleBasedStockSelector("unused.csv", MapMarketData({}))

        self.assertFalse(selector._is_waiting_for_next_breakout(bars))

    def test_rule_based_selector_returns_selection_details(self):
        tmp = case_dir("rule_selector_details")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,Waiting,SZ,30000000000,\n"
            "000002.SZ,Active,SZ,30000000000,\n",
            encoding="utf-8",
        )
        selector = RuleBasedStockSelector(
            str(universe),
            MapMarketData(
                {
                    "000001.SZ": make_selector_bars_without_prior_breakout("000001.SZ"),
                    "000002.SZ": make_selector_bars_with_intraday_active_trend("000002.SZ"),
                }
            ),
        )

        details = selector.select_with_details(date(2026, 5, 1))

        self.assertEqual([item.symbol for item in details.before_trend_filter], ["000001.SZ", "000002.SZ"])
        self.assertEqual([item.symbol for item in details.selected], ["000001.SZ"])
        self.assertEqual([item.symbol for item in details.excluded_by_active_trend], ["000002.SZ"])
        self.assertEqual(details.excluded_by_active_trend[0].reason, "active_turtle_trend")

    def test_rule_based_selector_can_limit_to_eligible_symbols(self):
        tmp = case_dir("rule_selector_eligible_symbols")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,Filtered,SZ,30000000000,\n"
            "000002.SZ,Eligible,SZ,30000000000,\n",
            encoding="utf-8",
        )
        selector = RuleBasedStockSelector(
            str(universe),
            MapMarketData(
                {
                    "000001.SZ": make_selector_bars_without_prior_breakout("000001.SZ"),
                    "000002.SZ": make_selector_bars_without_prior_breakout("000002.SZ"),
                }
            ),
            eligible_symbols={"000002.SZ"},
        )

        result = selector.select(date(2026, 5, 1))

        self.assertEqual([item.symbol for item in result], ["000002.SZ"])


class CandidatePoolRepositoryTests(unittest.TestCase):
    def test_replaces_pool_with_weekly_selection_and_active_positions(self):
        tmp = case_dir("candidate_pool")
        path = tmp / "candidates.csv"
        repository = CandidatePoolRepository(str(path))

        written = repository.replace_with_weekly_selection(
            selected=[
                StockCandidate("000001.SZ", "Ping An", "rule_based_turtle_universe"),
                StockCandidate("000002.SZ", "Vanke", "rule_based_turtle_universe"),
            ],
            positions={
                "000001.SZ": Position("000001.SZ", shares=100),
                "600000.SH": Position("600000.SH", strategy_status="LONG"),
                "000003.SZ": Position("000003.SZ"),
            },
        )

        with path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = {row["symbol"]: row for row in csv.DictReader(f)}

        self.assertEqual([candidate.symbol for candidate in written], ["000001.SZ", "000002.SZ", "600000.SH"])
        self.assertEqual(rows["000001.SZ"]["reason"], "weekly_selection;portfolio_position")
        self.assertEqual(rows["000002.SZ"]["reason"], "weekly_selection")
        self.assertEqual(rows["600000.SH"]["reason"], "portfolio_position")
        self.assertNotIn("000003.SZ", rows)
        self.assertEqual(rows["000001.SZ"]["status"], "")


class MarketDataTests(unittest.TestCase):
    def test_csv_provider_returns_standard_bars_and_quote(self):
        tmp = case_dir("market_data")
        path = tmp / "daily.csv"
        path.write_text(
            "date,symbol,open,high,low,close,volume\n"
            "2026-01-02,000001.SZ,9,10,8,9.5,100\n",
            encoding="utf-8",
        )

        provider = CsvMarketDataProvider(str(path))
        bars = provider.load_daily_bars("000001.SZ")
        quote = provider.get_quote("000001.SZ", at=datetime(2026, 1, 2, 10, 0))

        self.assertEqual(bars[0].symbol, "000001.SZ")
        self.assertEqual(quote.price, 9.5)

    def test_split_provider_uses_offline_bars_and_realtime_quote_provider(self):
        class QuoteProvider:
            def __init__(self):
                self.calls = []

            def get_quote(self, symbol: str, at: datetime | None = None):
                self.calls.append((symbol, at))
                return Quote(symbol, at or datetime(2026, 1, 2, 10, 0), 10.5)

        daily_provider = CountingMarketData({"000001.SZ": make_atr_bars()})
        quote_provider = QuoteProvider()
        provider = SplitMarketDataProvider(daily_provider, quote_provider)
        at = datetime(2026, 1, 2, 10, 0)

        bars = provider.load_daily_bars("000001.SZ", end_date=date(2026, 1, 2))
        quote = provider.get_quote("000001.SZ", at=at)

        self.assertEqual(daily_provider.calls, ["000001.SZ"])
        self.assertEqual(quote_provider.calls, [("000001.SZ", at)])
        self.assertEqual(bars[-1].symbol, "000001.SZ")
        self.assertEqual(quote.price, 10.5)

    def test_csv_provider_raises_when_quote_missing(self):
        tmp = case_dir("market_data_missing")
        path = tmp / "daily.csv"
        path.write_text("date,symbol,open,high,low,close,volume\n", encoding="utf-8")
        provider = CsvMarketDataProvider(str(path))

        with self.assertRaises(ValueError):
            provider.get_quote("000001.SZ")

    def test_akshare_provider_maps_history_quote_and_universe(self):
        tmp = case_dir("akshare_provider")
        client = FakeAkshareClient()
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", ak_client=client)

        bars = provider.load_daily_bars("000001.SZ", end_date=date(2026, 1, 10))
        quote = provider.get_quote("000001.SZ", at=datetime(2026, 1, 10, 10, 0))
        count = provider.export_stock_universe_csv(str(tmp / "stock_universe.csv"))

        self.assertEqual(client.hist_args["symbol"], "000001")
        self.assertEqual(bars[0].volume, 10000)
        self.assertEqual(bars[0].amount, 950000)
        self.assertEqual(quote.price, 10.1)
        self.assertEqual(count, 2)

        with (tmp / "stock_universe.csv").open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]["symbol"], "000001.SZ")
        self.assertEqual(rows[1]["symbol"], "430001.BJ")

    def test_akshare_quote_falls_back_to_sina_minute_and_logs_failures(self):
        client = FakeAkshareQuoteFallbackClient(successful_source="stock_zh_a_minute")
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", ak_client=client)

        with patch("builtins.print") as print_mock, patch("market_data.logging.warning") as warning_mock:
            quote = provider.get_quote("000001.SZ", at=datetime(2026, 1, 2, 10, 1))

        self.assertEqual(client.calls, ["stock_zh_a_spot_em", "stock_zh_a_minute"])
        self.assertEqual(client.minute_args, {"symbol": "sz000001", "period": "1", "adjust": ""})
        self.assertEqual(quote.price, 10.4)
        self.assertEqual(quote.open, 10.0)
        self.assertEqual(print_mock.call_count, 1)
        self.assertEqual(warning_mock.call_count, 1)

    def test_akshare_quote_falls_back_to_sina_spot(self):
        client = FakeAkshareQuoteFallbackClient(successful_source="stock_zh_a_spot")
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", ak_client=client)

        quote = provider.get_quote("000001.SZ", at=datetime(2026, 1, 2, 10, 2))

        self.assertEqual(client.calls, ["stock_zh_a_spot_em", "stock_zh_a_minute", "stock_zh_a_spot"])
        self.assertEqual(quote.price, 10.3)
        self.assertEqual(quote.high, 10.6)

    def test_akshare_quote_falls_back_to_tx_tick_with_price_only(self):
        client = FakeAkshareQuoteFallbackClient(successful_source="stock_zh_a_tick_tx_js")
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", ak_client=client)

        quote = provider.get_quote("000001.SZ", at=datetime(2026, 1, 2, 10, 2))

        self.assertEqual(
            client.calls,
            ["stock_zh_a_spot_em", "stock_zh_a_minute", "stock_zh_a_spot", "stock_zh_a_tick_tx_js"],
        )
        self.assertEqual(client.tick_args, {"symbol": "sz000001"})
        self.assertEqual(quote.price, 10.2)
        self.assertIsNone(quote.open)
        self.assertIsNone(quote.high)
        self.assertIsNone(quote.low)

    def test_akshare_quote_falls_back_to_xueqiu_spot(self):
        client = FakeAkshareQuoteFallbackClient(successful_source="stock_individual_spot_xq")
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", ak_client=client)

        quote = provider.get_quote("000001.SZ", at=datetime(2026, 1, 2, 10, 2))

        self.assertEqual(client.calls[-1], "stock_individual_spot_xq")
        self.assertEqual(client.xq_args, {"symbol": "SZ000001", "timeout": 30})
        self.assertEqual(quote.price, 10.6)
        self.assertEqual(quote.volume, 600)

    def test_akshare_quote_raises_with_all_source_failures(self):
        client = FakeAkshareQuoteFallbackClient(successful_source=None)
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", ak_client=client)

        with patch("builtins.print") as print_mock, patch("market_data.logging.warning") as warning_mock:
            with self.assertRaises(RuntimeError) as context:
                provider.get_quote("000001.SZ", at=datetime(2026, 1, 2, 10, 2))

        message = str(context.exception)
        for source in [
            "stock_zh_a_spot_em",
            "stock_zh_a_minute",
            "stock_zh_a_spot",
            "stock_zh_a_tick_tx_js",
            "stock_individual_spot_xq",
        ]:
            self.assertIn(source, message)
        self.assertEqual(print_mock.call_count, 5)
        self.assertEqual(warning_mock.call_count, 5)

    def test_akshare_provider_falls_back_to_sina_daily_history(self):
        client = FakeAkshareHistFailDailyOkClient()
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", ak_client=client)

        bars = provider.load_daily_bars("000001.SZ", end_date=date(2026, 1, 10))

        self.assertEqual(client.daily_args["symbol"], "sz000001")
        self.assertEqual(bars[0].symbol, "000001.SZ")
        self.assertEqual(bars[0].volume, 100)
        self.assertEqual(bars[0].amount, 950000)

    def test_akshare_sina_daily_injects_timeout_into_requests(self):
        client = FakeAkshareDailyTimeoutClient()
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", timeout=7, ak_client=client)
        observed = {}

        def fake_get(*args, **kwargs):
            observed["timeout"] = kwargs.get("timeout")

            class Response:
                status_code = 200

            return Response()

        with patch("requests.get", side_effect=fake_get):
            bars = provider.load_daily_bars("000001.SZ", end_date=date(2026, 1, 10))

        self.assertEqual(observed["timeout"], 7)
        self.assertEqual(bars[0].symbol, "000001.SZ")

    def test_akshare_cdr_symbol_uses_dedicated_cdr_daily_endpoint(self):
        client = FakeAkshareCdrClient()
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", history_source="sina", ak_client=client)

        bars = provider.load_daily_bars("689009.SH", end_date=date(2026, 7, 3))

        self.assertEqual(client.calls, [("cdr", "sh689009", "20260603", "20260703")])
        self.assertEqual(bars[-1].symbol, "689009.SH")
        self.assertEqual(bars[-1].trade_date, date(2026, 7, 3))
        self.assertEqual(bars[-1].close, 39.43)

    def test_akshare_suspended_reason_detects_no_trading_snapshot(self):
        provider = AkshareMarketDataProvider(lookback_days=30, adjust="qfq", history_source="sina", ak_client=FakeAkshareClient())

        class Response:
            text = 'var hq_str_sh688072="拓荆科技,0.000,832.000,832.000,0.000,0.000,0.000,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,2026-07-03,16:19:54,03,";'

        with patch("market_data.requests.get", return_value=Response()):
            reason = provider.suspended_reason("688072.SH", date(2026, 7, 3))

        self.assertIn("no trading", reason)
        self.assertIn("2026-07-03", reason)

    def test_eastmoney_provider_maps_direct_history_and_quote(self):
        session = FakeEastmoneySession()
        provider = EastmoneyMarketDataProvider(lookback_days=30, adjust="qfq", session=session)

        bars = provider.load_daily_bars("000001.SZ", end_date=date(2026, 1, 10))
        quote = provider.get_quote("000001.SZ", at=datetime(2026, 1, 10, 10, 0))

        self.assertEqual(session.calls[0]["params"]["secid"], "0.000001")
        self.assertEqual(session.calls[1]["params"]["secids"], "0.000001")
        self.assertEqual(bars[0].volume, 10000)
        self.assertEqual(bars[0].amount, 950000)
        self.assertEqual(quote.price, 10.52)
        self.assertEqual(quote.open, 10.74)

    def test_offline_store_merges_bars_and_serves_provider(self):
        tmp = case_dir("offline_store")
        store = OfflineDataStore(str(tmp / "offline"))
        first = [
            Bar("000001.SZ", date(2026, 1, 1), 9, 10, 8, 9.5, 100, 950000),
            Bar("000001.SZ", date(2026, 1, 2), 10, 11, 9, 10.5, 200, 2100000),
        ]
        second = [
            Bar("000001.SZ", date(2026, 1, 2), 10, 12, 9, 11.5, 300, 3450000),
            Bar("000001.SZ", date(2026, 1, 3), 11, 12, 10, 11.8, 400, 4720000),
        ]

        store.save_bars("000001.SZ", first)
        store.save_bars("000001.SZ", second)
        bars = OfflineMarketDataProvider(store).load_daily_bars("000001.SZ")

        self.assertEqual([bar.trade_date for bar in bars], [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)])
        self.assertEqual(bars[1].close, 11.5)
        self.assertEqual(store.latest_bar_date("000001.SZ"), date(2026, 1, 3))

    def test_offline_sync_saves_universe_and_symbol_bars(self):
        tmp = case_dir("offline_sync")
        store = OfflineDataStore(str(tmp / "offline"))
        market_data = CountingMarketData({"000001.SZ": make_selector_bars("000001.SZ")})
        sync = OfflineDataSync(
            store=store,
            universe_provider=FakeUniverseProvider(),
            market_data_provider=market_data,
            workers=1,
        )

        universe_count = sync.sync_universe()
        success_count, failures = sync.sync_bars()

        self.assertEqual(universe_count, 1)
        self.assertEqual(success_count, 1)
        self.assertEqual(failures, [])
        self.assertEqual(market_data.calls, ["000001.SZ"])
        self.assertEqual(len(store.load_bars("000001.SZ")), 121)

    def test_offline_sync_can_refresh_market_caps_without_touching_bars(self):
        tmp = case_dir("offline_market_caps")
        store = OfflineDataStore(str(tmp / "offline"))
        store.save_universe(
            [
                {
                    "symbol": "000001.SZ",
                    "name": "Normal",
                    "exchange": "SZ",
                    "market_cap": "0",
                    "status": "",
                }
            ]
        )
        store.save_bars("000001.SZ", make_selector_bars("000001.SZ"))
        sync = OfflineDataSync(
            store=store,
            universe_provider=FakeMarketCapUniverseProvider(),
            market_data_provider=CountingMarketData({}),
            workers=1,
        )

        updated_count, failures = sync.sync_market_caps()

        self.assertEqual(updated_count, 1)
        self.assertEqual(failures, [])
        self.assertEqual(store.load_universe()[0]["market_cap"], "33000000000")
        self.assertEqual(len(store.load_bars("000001.SZ")), 121)

    def test_offline_sync_market_caps_can_skip_existing(self):
        tmp = case_dir("offline_market_caps_skip_existing")
        store = OfflineDataStore(str(tmp / "offline"))
        store.save_universe(
            [
                {"symbol": "000001.SZ", "name": "A", "exchange": "SZ", "market_cap": "0", "status": ""},
                {"symbol": "000002.SZ", "name": "B", "exchange": "SZ", "market_cap": "22000000000", "status": ""},
            ]
        )
        provider = FakeSingleMarketCapProvider()
        sync = OfflineDataSync(
            store=store,
            universe_provider=provider,
            market_data_provider=CountingMarketData({}),
            workers=1,
        )

        updated_count, failures = sync.sync_market_caps(skip_existing=True)

        self.assertEqual(updated_count, 1)
        self.assertEqual(failures, [])
        self.assertEqual(provider.calls, ["000001.SZ"])
        self.assertEqual(store.load_universe()[1]["market_cap"], "22000000000")

    def test_offline_sync_market_caps_can_use_explicit_updated_at(self):
        tmp = case_dir("offline_market_caps_updated_at")
        store = OfflineDataStore(str(tmp / "offline"))
        store.save_universe(
            [
                {"symbol": "000001.SZ", "name": "A", "exchange": "SZ", "market_cap": "0", "status": ""},
            ]
        )
        sync = OfflineDataSync(
            store=store,
            universe_provider=FakeMarketCapUniverseProvider(),
            market_data_provider=CountingMarketData({}),
            workers=1,
        )

        updated_count, failures = sync.sync_market_caps(updated_at=date(2026, 5, 1))

        row = store.load_universe()[0]
        self.assertEqual(updated_count, 1)
        self.assertEqual(failures, [])
        self.assertEqual(row["market_cap"], "33000000000")
        self.assertEqual(row["updated_at"], "2026-05-01")

    def test_offline_sync_market_caps_logs_explicit_batch_errors(self):
        tmp = case_dir("offline_market_caps_error_logging")
        store = OfflineDataStore(str(tmp / "offline"))
        store.save_universe(
            [
                {"symbol": "000001.SZ", "name": "A", "exchange": "SZ", "market_cap": "0", "status": ""},
                {"symbol": "000002.SZ", "name": "B", "exchange": "SZ", "market_cap": "0", "status": ""},
            ]
        )
        messages = []
        sync = OfflineDataSync(
            store=store,
            universe_provider=FailingMarketCapProvider(),
            market_data_provider=CountingMarketData({}),
            workers=1,
            progress_callback=messages.append,
        )

        updated_count, failures = sync.sync_market_caps()

        self.assertEqual(updated_count, 0)
        self.assertEqual(len(failures), 2)
        self.assertTrue(any(message.startswith("[market_caps_error]") for message in messages))

    def test_offline_store_skips_and_repairs_malformed_and_suspicious_bar_rows(self):
        tmp = case_dir("offline_bad_bars")
        store = OfflineDataStore(str(tmp / "offline"))
        store.daily_dir.mkdir(parents=True)
        path = store.daily_dir / "000001.SZ.csv"
        path.write_text(
            "date,symbol,open,high,low,close,volume,amount\n"
            "2026-05-01,000001.SZ,9.0000,10.0000,8.0000,9.5000,100,950.00\n"
            "5779372650.00\n"
            "2026-05-02,000001.SZ,9.5000,10.5000,9.0000,10.0000,1,\n"
            "2026-05-02,000001.SZ,9.5000,10.5000,9.0000,10.0000,200,2000.00\n",
            encoding="utf-8-sig",
        )

        bars = store.load_bars("000001.SZ")
        store.save_bars("000001.SZ", [])
        repaired = path.read_text(encoding="utf-8-sig")

        self.assertEqual([bar.trade_date for bar in bars], [date(2026, 5, 1), date(2026, 5, 2)])
        self.assertEqual(bars[-1].volume, 200)
        self.assertNotIn("5779372650.00", repaired)
        self.assertNotIn(",1,", repaired)

    def test_offline_bar_validation_accepts_matching_tail_dates(self):
        tmp = case_dir("offline_validation_matching_tail")
        store = OfflineDataStore(str(tmp / "offline"))
        bars = make_selector_bars("000001.SZ", count=130)
        expected_dates = tuple(bar.trade_date for bar in bars[-121:])
        store.save_bars("000001.SZ", bars)

        issues = _offline_bar_validation_issues(
            store,
            ["000001.SZ"],
            expected_dates,
            expected_dates[-1],
        )

        self.assertEqual(issues, [])

    def test_offline_bar_validation_fails_missing_middle_date(self):
        tmp = case_dir("offline_validation_missing_middle")
        store = OfflineDataStore(str(tmp / "offline"))
        bars = make_selector_bars("000001.SZ", count=121)
        missing_date = bars[60].trade_date
        store.save_bars("000001.SZ", [bar for bar in bars if bar.trade_date != missing_date])

        issues = _offline_bar_validation_issues(
            store,
            ["000001.SZ"],
            tuple(bar.trade_date for bar in bars),
            bars[-1].trade_date,
        )

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].symbol, "000001.SZ")
        self.assertEqual(issues[0].latest, bars[-1].trade_date)
        self.assertEqual(issues[0].missing_dates, (missing_date,))

    def test_offline_bar_validation_accepts_extra_old_history(self):
        tmp = case_dir("offline_validation_extra_old")
        store = OfflineDataStore(str(tmp / "offline"))
        bars = make_selector_bars("000001.SZ", count=121)
        extra_old = [
            Bar(
                symbol="000001.SZ",
                trade_date=bars[0].trade_date - timedelta(days=2),
                open=9.0,
                high=10.0,
                low=8.0,
                close=9.5,
                volume=1000000,
                amount=950000,
            )
        ]
        store.save_bars("000001.SZ", extra_old + bars)

        issues = _offline_bar_validation_issues(
            store,
            ["000001.SZ"],
            tuple(bar.trade_date for bar in bars),
            bars[-1].trade_date,
        )

        self.assertEqual(issues, [])

    def test_offline_bar_validation_treats_filtered_bad_rows_as_missing(self):
        tmp = case_dir("offline_validation_filtered_bad_row")
        store = OfflineDataStore(str(tmp / "offline"))
        store.daily_dir.mkdir(parents=True)
        path = store.daily_dir / "000001.SZ.csv"
        path.write_text(
            "date,symbol,open,high,low,close,volume,amount\n"
            "2026-05-01,000001.SZ,9.0000,10.0000,8.0000,9.5000,100,950.00\n"
            "2026-05-02,000001.SZ,9.5000,10.5000,9.0000,10.0000,1,\n",
            encoding="utf-8-sig",
        )

        issues = _offline_bar_validation_issues(
            store,
            ["000001.SZ"],
            (date(2026, 5, 1), date(2026, 5, 2)),
            date(2026, 5, 2),
        )

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].missing_dates, (date(2026, 5, 2),))

    def test_resolve_expected_trade_dates_uses_probe_tail(self):
        args = WeeklyArgs()
        args.validation_window = 121
        bars = make_selector_bars("000001.SZ", count=130)
        provider = CountingMarketData({"000001.SZ": bars})

        expected_dates = _resolve_expected_trade_dates(args, provider, bars[-1].trade_date)

        self.assertEqual(len(expected_dates), 121)
        self.assertEqual(expected_dates[0], bars[-121].trade_date)
        self.assertEqual(expected_dates[-1], bars[-1].trade_date)

    def test_resolve_expected_trade_dates_fails_when_probe_has_too_few_bars(self):
        args = WeeklyArgs()
        args.validation_window = 121
        bars = make_selector_bars("000001.SZ", count=120)
        provider = CountingMarketData({"000001.SZ": bars})

        with self.assertRaisesRegex(RuntimeError, "less than required window"):
            _resolve_expected_trade_dates(args, provider, bars[-1].trade_date)

    def test_resolve_expected_trade_dates_fails_when_probe_latest_mismatches_target(self):
        args = WeeklyArgs()
        args.validation_window = 121
        bars = make_selector_bars("000001.SZ", count=121)
        provider = CountingMarketData({"000001.SZ": bars})

        with self.assertRaisesRegex(RuntimeError, "does not match target trade date"):
            _resolve_expected_trade_dates(args, provider, bars[-1].trade_date + timedelta(days=1))

    def test_rule_selector_can_use_offline_provider(self):
        tmp = case_dir("offline_selection")
        store = OfflineDataStore(str(tmp / "offline"))
        store.save_universe(FakeUniverseProvider().load_universe())
        store.save_bars("000001.SZ", make_selector_bars_without_prior_breakout("000001.SZ"))

        selector = RuleBasedStockSelector(
            universe_csv_path=str(store.universe_path),
            market_data=OfflineMarketDataProvider(store),
        )

        result = selector.select(date(2026, 5, 1))

        self.assertEqual([item.symbol for item in result], ["000001.SZ"])

    def test_weekly_update_reuses_offline_universe_and_writes_selection(self):
        tmp = case_dir("weekly_update")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        preselection_output = tmp / "preselection.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        store.save_bars("000001.SZ", make_selector_bars("000001.SZ", count=120))

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.preselection_output = str(preselection_output)
        args.limit = 1
        args.failures_csv = str(tmp / "failures.csv")
        args.target_date = "2026-05-01"

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=CountingMarketData({"000001.SZ": make_selector_bars("000001.SZ")})),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
        ):
            bar_count, bar_failures, market_cap_count, market_cap_failures, output_path = run_weekly_update(args)

        self.assertEqual(bar_count, 1)
        self.assertEqual(bar_failures, 0)
        self.assertEqual(market_cap_count, 1)
        self.assertEqual(market_cap_failures, 0)
        self.assertEqual(output_path, output)
        self.assertTrue(output.exists())
        self.assertTrue(preselection_output.exists())
        self.assertEqual(store.load_universe()[0]["symbol"], "000001.SZ")
        self.assertEqual(store.load_universe()[0]["updated_at"], "2026-05-01")
        self.assertGreater(len(store.load_bars("000001.SZ")), 120)

    def test_weekly_update_writes_preselection_before_trend_filter(self):
        tmp = case_dir("weekly_update_preselection")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        preselection_output = tmp / "preselection.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(
            [
                {
                    "symbol": "000001.SZ",
                    "name": "ActiveTrend",
                    "exchange": "SZ",
                    "market_cap": "30000000000",
                    "status": "",
                }
            ]
        )
        bars = make_selector_bars_with_intraday_active_trend("000001.SZ")
        store.save_bars("000001.SZ", bars)
        market_data = CountingMarketData({"000001.SZ": bars})

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.preselection_output = str(preselection_output)
        args.target_date = bars[-1].trade_date.isoformat()
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=market_data),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
        ):
            bar_count, bar_failures, _market_cap_count, _market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(bar_count, 0)
        self.assertEqual(bar_failures, 0)
        self.assertTrue(output.exists())
        self.assertTrue(preselection_output.exists())
        with preselection_output.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([row["symbol"] for row in rows], ["000001.SZ"])
        self.assertEqual(Path(output).read_text(encoding="utf-8-sig").splitlines()[0], "symbol,name,reason")

    def test_weekly_update_uses_selector_profile_from_args(self):
        tmp = case_dir("weekly_update_selector_profile")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        preselection_output = tmp / "preselection.csv"
        selection_csv = tmp / "selection.csv"
        selection_csv.write_text(
            "symbol,name,reason,status\n"
            "000001.SZ,ProfileChoice,from_profile,\n",
            encoding="utf-8",
        )
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        store.save_bars("000001.SZ", make_selector_bars_without_prior_breakout("000001.SZ"))

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.preselection_output = str(preselection_output)
        args.target_date = "2026-05-01"
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True
        args.selector_settings = build_inline_selector_settings(
            "csv",
            {
                "csv_path": str(selection_csv),
            },
            profile_name="candidate_pool",
        )
        args.selector_profile = "candidate_pool"

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=CountingMarketData({"000001.SZ": make_selector_bars_without_prior_breakout("000001.SZ")})),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
        ):
            run_weekly_update(args)

        with output.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(
            rows,
            [
                {
                    "symbol": "000001.SZ",
                    "name": "ProfileChoice",
                    "reason": "from_profile",
                }
            ],
        )

    def test_weekly_update_serial_bar_sync_does_not_sleep_between_symbols(self):
        tmp = case_dir("weekly_update_serial_no_sleep")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        store.save_bars("000001.SZ", make_selector_bars("000001.SZ", count=120))

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "2026-05-01"
        args.request_delay = 0.5
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=CountingMarketData({"000001.SZ": make_selector_bars("000001.SZ")})),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
            patch("run_weekly_update.time.sleep") as sleep,
        ):
            bar_count, bar_failures, _market_cap_count, _market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(bar_count, 1)
        self.assertEqual(bar_failures, 0)
        sleep.assert_not_called()

    def test_weekly_update_does_not_send_selection_email_by_default(self):
        tmp = case_dir("weekly_update_no_notify")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        store.save_bars("000001.SZ", make_selector_bars_without_prior_breakout("000001.SZ"))

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "2026-05-01"
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=CountingMarketData({"000001.SZ": make_selector_bars_without_prior_breakout("000001.SZ")})),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
            patch("run_weekly_update.build_notification_service") as build_notification_service,
        ):
            run_weekly_update(args)

        build_notification_service.assert_not_called()

    def test_weekly_update_can_send_selection_email(self):
        tmp = case_dir("weekly_update_notify")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(
            [
                {"symbol": "000001.SZ", "name": "Waiting", "exchange": "SZ", "market_cap": "30000000000", "status": ""},
                {"symbol": "000002.SZ", "name": "Active", "exchange": "SZ", "market_cap": "30000000000", "status": ""},
            ]
        )
        store.save_bars("000001.SZ", make_selector_bars_without_prior_breakout("000001.SZ"))
        store.save_bars("000002.SZ", make_selector_bars_with_intraday_active_trend("000002.SZ"))
        notifier = FakeNotificationService()

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "2026-05-01"
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True
        args.notify_selection = True

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=CountingMarketData({"000001.SZ": make_selector_bars_without_prior_breakout("000001.SZ")})),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
            patch("run_weekly_update.build_notification_service", return_value=notifier),
        ):
            run_weekly_update(args)

        self.assertEqual(len(notifier.selection_reports), 1)
        report = notifier.selection_reports[0]
        self.assertEqual([item.symbol for item in report.before_trend_filter], ["000001.SZ", "000002.SZ"])
        self.assertEqual([item.symbol for item in report.selected], ["000001.SZ"])
        self.assertEqual([item.symbol for item in report.excluded_by_active_trend], ["000002.SZ"])
        self.assertEqual(report.output_path, output)

    def test_weekly_update_skips_up_to_date_bars(self):
        tmp = case_dir("weekly_update_skip_latest")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        store.save_bars("000001.SZ", make_selector_bars("000001.SZ"))
        market_data = CountingMarketData({"000001.SZ": make_selector_bars("000001.SZ")})

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "2026-05-01"
        args.failures_csv = str(tmp / "failures.csv")

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=market_data),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
        ):
            bar_count, bar_failures, market_cap_count, market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(bar_count, 0)
        self.assertEqual(bar_failures, 0)
        self.assertEqual(market_cap_count, 1)
        self.assertEqual(market_cap_failures, 0)
        self.assertEqual(market_data.calls, ["000001.SZ"])

    def test_weekly_update_syncs_bars_when_validation_finds_missing_middle_date(self):
        tmp = case_dir("weekly_update_validation_syncs_missing_middle")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        complete_bars = make_selector_bars_without_prior_breakout("000001.SZ")
        missing_date = complete_bars[60].trade_date
        store.save_bars("000001.SZ", [bar for bar in complete_bars if bar.trade_date != missing_date])
        market_data = CountingMarketData({"000001.SZ": complete_bars})

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = complete_bars[-1].trade_date.isoformat()
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=market_data),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
        ):
            bar_count, bar_failures, _market_cap_count, _market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(bar_count, 1)
        self.assertEqual(bar_failures, 0)
        self.assertEqual(market_data.calls, ["000001.SZ", "000001.SZ"])
        self.assertEqual(
            _offline_bar_validation_issues(
                store,
                ["000001.SZ"],
                tuple(bar.trade_date for bar in complete_bars),
                complete_bars[-1].trade_date,
            ),
            [],
        )
        self.assertTrue(output.exists())

    def test_weekly_update_writes_output_when_validation_still_missing_after_sync(self):
        tmp = case_dir("weekly_update_validation_does_not_block_after_sync")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        complete_bars = make_selector_bars_without_prior_breakout("000001.SZ")
        missing_date = complete_bars[60].trade_date
        incomplete_bars = [bar for bar in complete_bars if bar.trade_date != missing_date]
        store.save_bars("000001.SZ", incomplete_bars)

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = complete_bars[-1].trade_date.isoformat()
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True

        providers = [
            CountingMarketData({"000001.SZ": complete_bars}),
            CountingMarketData({"000001.SZ": complete_bars}),
            CountingMarketData({"000001.SZ": incomplete_bars}),
        ]
        with (
            patch("run_weekly_update.build_market_data_provider", side_effect=providers),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
        ):
            bar_count, bar_failures, _market_cap_count, _market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(bar_count, 1)
        self.assertEqual(bar_failures, 0)
        self.assertTrue(output.exists())
        self.assertFalse(Path(args.failures_csv).exists())

    def test_weekly_update_skips_fresh_market_caps(self):
        tmp = case_dir("weekly_update_skip_market_caps")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(
            [
                {
                    "symbol": "000001.SZ",
                    "name": "Normal",
                    "exchange": "SZ",
                    "market_cap": "30000000000",
                    "status": "",
                    "updated_at": "2026-05-01",
                }
            ]
        )
        store.save_bars("000001.SZ", make_selector_bars("000001.SZ"))
        market_data = CountingMarketData({"000001.SZ": make_selector_bars("000001.SZ")})
        market_caps = CountingMarketCapProvider()

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "2026-05-01"
        args.failures_csv = str(tmp / "failures.csv")

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=market_data),
            patch("run_weekly_update.build_universe_provider", return_value=market_caps),
        ):
            _bar_count, _bar_failures, market_cap_count, market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(market_cap_count, 0)
        self.assertEqual(market_cap_failures, 0)
        self.assertEqual(market_caps.calls, [])

    def test_weekly_update_auto_target_uses_provider_latest_date(self):
        tmp = case_dir("weekly_update_provider_target")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        store.save_bars("000001.SZ", make_selector_bars("000001.SZ"))
        fresh_bars = append_selector_bar(make_selector_bars("000001.SZ"), date(2026, 5, 2))
        market_data = CountingMarketData({"000001.SZ": fresh_bars})

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "auto"
        args.failures_csv = str(tmp / "failures.csv")

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=market_data),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
        ):
            bar_count, bar_failures, _market_cap_count, _market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(bar_count, 1)
        self.assertEqual(bar_failures, 0)
        self.assertEqual(market_data.calls, ["000001.SZ", "000001.SZ", "000001.SZ"])
        self.assertEqual(store.latest_bar_date("000001.SZ"), date(2026, 5, 2))

    def test_weekly_update_auto_target_fails_without_probe_bars(self):
        tmp = case_dir("weekly_update_auto_target_no_probe")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "auto"
        args.failures_csv = str(tmp / "failures.csv")

        with (
            patch("run_weekly_update.build_market_data_provider", return_value=CountingMarketData({})),
            patch("run_weekly_update.build_universe_provider", return_value=FakeMarketCapUniverseProvider()),
        ):
            with self.assertRaises(RuntimeError):
                run_weekly_update(args)

        self.assertFalse(output.exists())

    def test_weekly_update_excludes_symbols_stale_after_bar_sync(self):
        tmp = case_dir("weekly_update_excludes_stale_after_sync")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(FakeUniverseProvider().load_universe())
        stale_bars = make_selector_bars_without_prior_breakout("000001.SZ")
        store.save_bars("000001.SZ", stale_bars)
        market_data = CountingMarketData({"000001.SZ": stale_bars})

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "2026-05-02"
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True
        args.validate_offline_bars = False

        with patch("run_weekly_update.build_market_data_provider", return_value=market_data):
            bar_count, bar_failures, _market_cap_count, _market_cap_failures, _ = run_weekly_update(args)

        with output.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(bar_count, 0)
        self.assertEqual(bar_failures, 1)
        self.assertEqual(rows, [])

    def test_weekly_update_selection_scope_filters_static_and_market_cap_rules(self):
        tmp = case_dir("weekly_update_selection_scope")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(
            [
                {"symbol": "000001.SZ", "name": "Normal", "exchange": "SZ", "market_cap": "30000000000", "status": ""},
                {"symbol": "000002.SZ", "name": "Small", "exchange": "SZ", "market_cap": "10000000000", "status": ""},
                {"symbol": "000003.SZ", "name": "ST Bad", "exchange": "SZ", "market_cap": "30000000000", "status": ""},
                {"symbol": "430001.BJ", "name": "Beijing", "exchange": "BJ", "market_cap": "30000000000", "status": ""},
            ]
        )
        market_data = CountingMarketData({"000001.SZ": make_selector_bars("000001.SZ")})

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "2026-05-01"
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True

        with patch("run_weekly_update.build_market_data_provider", return_value=market_data):
            bar_count, bar_failures, _market_cap_count, _market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(bar_count, 1)
        self.assertEqual(bar_failures, 0)
        self.assertEqual(market_data.calls, ["000001.SZ", "000001.SZ"])

    def test_weekly_update_selection_scope_ignores_hyphen_market_cap(self):
        tmp = case_dir("weekly_update_selection_scope_hyphen_market_cap")
        root = tmp / "offline"
        output = tmp / "weekly.csv"
        store = OfflineDataStore(str(root))
        store.save_universe(
            [
                {"symbol": "000001.SZ", "name": "UnknownCap", "exchange": "SZ", "market_cap": "-", "status": ""},
            ]
        )
        market_data = CountingMarketData({"000001.SZ": make_selector_bars("000001.SZ")})

        args = WeeklyArgs()
        args.root = str(root)
        args.output = str(output)
        args.target_date = "2026-05-01"
        args.failures_csv = str(tmp / "failures.csv")
        args.skip_market_cap_refresh = True

        with patch("run_weekly_update.build_market_data_provider", return_value=market_data):
            bar_count, bar_failures, _market_cap_count, _market_cap_failures, _ = run_weekly_update(args)

        self.assertEqual(bar_count, 0)
        self.assertEqual(bar_failures, 0)
        with output.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows, [])

    def test_fallback_market_data_provider_uses_fallback_on_failure(self):
        fallback = CountingMarketData({"000001.SZ": make_selector_bars("000001.SZ")})
        provider = FallbackMarketDataProvider(FailingProvider(), fallback)

        bars = provider.load_daily_bars("000001.SZ")

        self.assertEqual(len(bars), 121)
        self.assertEqual(fallback.calls, ["000001.SZ"])

    def test_akshare_universe_provider_maps_rows(self):
        provider = AkshareStockUniverseProvider(ak_client=FakeAkshareClient())

        rows = provider.load_universe()

        self.assertEqual(rows[0]["symbol"], "000001.SZ")
        self.assertEqual(rows[0]["market_cap"], "30000000000")
        self.assertEqual(rows[1]["symbol"], "430001.BJ")

    def test_akshare_universe_provider_can_skip_market_cap_when_spot_fails(self):
        provider = AkshareStockUniverseProvider(ak_client=FakeAkshareNoSpotClient())

        rows = provider.load_universe()

        self.assertEqual(rows[0]["symbol"], "000001.SZ")
        self.assertEqual(rows[0]["name"], "Ping An")
        self.assertEqual(rows[0]["market_cap"], "0")

    def test_eastmoney_universe_provider_paginates_market_caps(self):
        session = FakeEastmoneyUniverseSession()
        provider = EastmoneyStockUniverseProvider(session=session, page_size=2)

        rows = provider.load_universe()

        self.assertEqual([row["symbol"] for row in rows], ["000001.SZ", "600000.SH", "000002.SZ"])
        self.assertEqual(rows[0]["market_cap"], "33000000000")
        self.assertEqual([call["params"]["pz"] for call in session.calls], [2, 2])

    def test_eastmoney_universe_provider_loads_single_stock_market_cap(self):
        session = FakeEastmoneyUniverseSession()
        provider = EastmoneyStockUniverseProvider(session=session)

        row = provider.load_market_cap("000001.SZ")

        self.assertEqual(row["symbol"], "000001.SZ")
        self.assertEqual(row["market_cap"], "33000000000")
        self.assertEqual(session.calls[0]["params"]["secids"], "0.000001")

    def test_tencent_universe_provider_loads_market_caps(self):
        session = FakeTencentSession()
        provider = TencentStockUniverseProvider(session=session)

        rows = provider.load_market_caps(["300009.SZ", "920992.BJ"])

        self.assertEqual([row["symbol"] for row in rows], ["300009.SZ", "920992.BJ"])
        self.assertEqual(rows[0]["market_cap"], "12814000000")
        self.assertEqual(rows[1]["market_cap"], "1237000000")
        self.assertIn("sz300009,bj920992", session.calls[0]["url"])

    def test_fallback_universe_provider_uses_market_cap_fallback_on_failure(self):
        fallback = TencentStockUniverseProvider(session=FakeTencentSession())
        provider = FallbackStockUniverseProvider(FailingMarketCapProvider(), fallback)

        rows = provider.load_market_caps(["300009.SZ"])

        self.assertEqual(rows[0]["symbol"], "300009.SZ")
        self.assertEqual(rows[0]["market_cap"], "12814000000")

    def test_fallback_universe_provider_fills_missing_market_caps(self):
        fallback = TencentStockUniverseProvider(session=FakeTencentSession())
        provider = FallbackStockUniverseProvider(PartialMarketCapProvider(), fallback)

        rows = provider.load_market_caps(["000001.SZ", "300009.SZ"])

        self.assertEqual([row["symbol"] for row in rows], ["000001.SZ", "300009.SZ"])
        self.assertEqual(rows[0]["market_cap"], "33000000000")
        self.assertEqual(rows[1]["market_cap"], "12814000000")

    def test_fallback_universe_provider_treats_hyphen_market_cap_as_missing(self):
        fallback = TencentStockUniverseProvider(session=FakeTencentSession())
        provider = FallbackStockUniverseProvider(HyphenMarketCapProvider(), fallback)

        rows = provider.load_market_caps(["000001.SZ", "300009.SZ"])
        by_symbol = {row["symbol"]: row for row in rows}

        self.assertEqual(by_symbol["000001.SZ"]["market_cap"], "-")
        self.assertEqual(by_symbol["300009.SZ"]["market_cap"], "12814000000")

    def test_fallback_universe_provider_uses_fallback_on_failure(self):
        fallback = FakeUniverseProvider()
        provider = FallbackStockUniverseProvider(FailingProvider(), fallback)

        rows = provider.load_universe()

        self.assertEqual(rows[0]["symbol"], "000001.SZ")


class StrategyTests(unittest.TestCase):
    def test_atr_position_sizer_rounds_to_a_share_lot_size(self):
        size = AtrPositionSizer(
            account_equity=100_000,
            risk_per_trade=0.01,
            lot_size=100,
            stop_atr_multiple=2,
        ).size(price=20.0, atr=0.8)

        self.assertEqual(size.risk_amount, 1000)
        self.assertEqual(size.shares, 600)
        self.assertEqual(size.notional, 12000)
        self.assertAlmostEqual(size.stop_loss, 18.4)

    def test_buy_breakout_fires_immediately_above_55_day_high(self):
        strategy = TurtleStrategyEngine(
            55,
            20,
            20,
            0.01,
            confirm_minutes=0,
            account_equity=100_000,
        )
        candidate = StockCandidate("000001.SZ")
        bars = make_atr_bars(count=56, high=10.0, low=9.0, close=9.5)
        start = datetime(2026, 1, 2, 10, 0)

        first = strategy.on_quote(candidate, bars, Quote("000001.SZ", start, 10.5), Position("000001.SZ"))
        duplicate = strategy.on_quote(
            candidate,
            bars,
            Quote("000001.SZ", start + timedelta(minutes=1), 10.8),
            Position("000001.SZ"),
        )

        self.assertEqual(first[0].action, "BUY")
        self.assertIn("55-day high", first[0].reason)
        self.assertEqual(first[0].suggested_shares, 500)
        self.assertEqual(first[0].suggested_notional, 5250)
        self.assertAlmostEqual(first[0].atr, 1.0)
        self.assertAlmostEqual(first[0].stop_loss, 8.5)
        self.assertEqual(duplicate, [])

    def test_buy_signal_ignores_current_day_bar(self):
        strategy = TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0)
        candidate = StockCandidate("000001.SZ")
        bars = make_atr_bars(count=56, high=10.0, low=9.0, close=9.5)
        bars.append(
            Bar(
                symbol="000001.SZ",
                trade_date=date(2026, 1, 2),
                open=9.0,
                high=12.0,
                low=9.0,
                close=11.0,
                volume=1000000,
            )
        )
        start = datetime(2026, 1, 2, 10, 0)

        signals = strategy.on_quote(candidate, bars, Quote("000001.SZ", start, 10.5), Position("000001.SZ"))

        self.assertEqual(signals[0].action, "BUY")

    def test_no_buy_signal_without_55_day_breakout(self):
        strategy = TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0)
        candidate = StockCandidate("000001.SZ")
        bars = make_atr_bars(count=56, high=10.0, low=9.0, close=9.5)
        start = datetime(2026, 1, 2, 10, 0)

        signals = strategy.on_quote(candidate, bars, Quote("000001.SZ", start, 10.0), Position("000001.SZ"))

        self.assertEqual(signals, [])

    def test_sell_signal_for_strategy_position_below_20_day_low(self):
        strategy = TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0)
        candidate = StockCandidate("000001.SZ")
        bars = make_atr_bars(count=56, high=10.0, low=8.0, close=9.5)
        start = datetime(2026, 1, 2, 10, 0)
        position = Position("000001.SZ", strategy_status="LONG")

        signals = strategy.on_quote(candidate, bars, Quote("000001.SZ", start, 7.5), position)

        self.assertEqual(signals[0].action, "SELL")
        self.assertIn("20-day low", signals[0].reason)

    def test_sell_signal_for_strategy_position_at_fixed_stop_loss(self):
        strategy = TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0)
        candidate = StockCandidate("000001.SZ")
        bars = make_atr_bars(count=56, high=10.0, low=8.0, close=9.5)
        start = datetime(2026, 1, 2, 10, 0)
        position = Position("000001.SZ", strategy_status="LONG", strategy_stop_loss=8.5)

        signals = strategy.on_quote(candidate, bars, Quote("000001.SZ", start, 8.5), position)

        self.assertEqual(signals[0].action, "SELL")
        self.assertIn("fixed stop loss", signals[0].reason)

    def test_no_sell_signal_without_20_day_breakdown(self):
        strategy = TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0)
        candidate = StockCandidate("000001.SZ")
        bars = make_atr_bars(count=56, high=10.0, low=8.0, close=9.5)
        start = datetime(2026, 1, 2, 10, 0)
        position = Position("000001.SZ", strategy_status="LONG")

        signals = strategy.on_quote(candidate, bars, Quote("000001.SZ", start, 8.0), position)

        self.assertEqual(signals, [])


class ServiceTests(unittest.TestCase):
    def test_build_weekly_update_args_prefers_safer_bar_defaults(self):
        args = build_weekly_update_args({"service": {"weekly_selection": {}}}, datetime(2026, 6, 28, 0, 30))

        self.assertEqual(args.akshare_history_source, "auto")
        self.assertEqual(args.bar_batch_size, 5)
        self.assertEqual(args.bar_timeout_seconds, 60)

    def test_effective_bar_timeout_accounts_for_batch_pacing(self):
        args = WeeklyArgs()
        args.request_delay = 2.0
        args.bar_batch_size = 20
        args.bar_timeout_seconds = 15

        self.assertEqual(_effective_bar_timeout_seconds(args), 70.0)

    def test_sync_weekly_bars_does_not_retry_suspended_failures(self):
        tmp = case_dir("weekly_update_skip_suspended_retry")
        store = OfflineDataStore(str(tmp / "offline"))
        args = WeeklyArgs()
        args.bar_worker_mode = "process"
        args.final_retry_provider = "eastmoney"

        suspended = [("688072.SH", "suspended: sina realtime shows no trading on 2026-07-03")]
        with (
            patch("run_weekly_update._sync_bars_process", return_value=(0, suspended)),
            patch("run_weekly_update._sync_bars_serial") as sync_bars_serial,
        ):
            success_count, failures = _sync_weekly_bars(args, store, ["688072.SH"], date(2026, 7, 3))

        self.assertEqual(success_count, 0)
        self.assertEqual(failures, suspended)
        sync_bars_serial.assert_not_called()

    def test_scheduler_runs_weekly_once_and_intraday_once_per_minute(self):
        weekly_calls = []
        intraday_calls = []
        service = ScheduledService(
            weekly_job=lambda now: weekly_calls.append(now),
            intraday_job=lambda now: intraday_calls.append(now),
            sessions=[TradingSession.parse("09:30-11:30"), TradingSession.parse("13:00-15:00")],
            intraday_interval_seconds=60,
        )

        service.tick(datetime(2026, 6, 28, 0, 29))
        service.tick(datetime(2026, 6, 28, 0, 30))
        service.tick(datetime(2026, 6, 28, 1, 0))
        service.tick(datetime(2026, 6, 29, 9, 29))
        service.tick(datetime(2026, 6, 29, 9, 30))
        service.tick(datetime(2026, 6, 29, 9, 30, 30))
        service.tick(datetime(2026, 6, 29, 9, 31))
        service.tick(datetime(2026, 6, 29, 11, 31))

        self.assertEqual([item.time() for item in weekly_calls], [datetime(2026, 6, 28, 0, 30).time()])
        self.assertEqual(
            [item.time() for item in intraday_calls],
            [datetime(2026, 6, 29, 9, 30).time(), datetime(2026, 6, 29, 9, 31).time()],
        )

    def test_scheduler_logs_job_errors_without_raising(self):
        def failing_job(now):
            raise RuntimeError("scan failed")

        service = ScheduledService(
            weekly_job=failing_job,
            intraday_job=failing_job,
            sessions=[TradingSession.parse("09:30-11:30")],
        )

        with patch("builtins.print") as print_mock, patch("service.logging.exception") as exception_mock:
            service.tick(datetime(2026, 6, 28, 0, 30))
            service.tick(datetime(2026, 6, 29, 9, 30))

        self.assertEqual(exception_mock.call_count, 2)
        self.assertEqual(print_mock.call_count, 4)

    def test_weekly_selection_job_writes_candidate_pool_from_output_and_positions(self):
        tmp = case_dir("weekly_selection_job")
        output_path = tmp / "weekly.csv"
        output_path.write_text(
            "symbol,name,reason\n"
            "000001.SZ,Ping An,rule_based_turtle_universe\n",
            encoding="utf-8",
        )
        portfolio_path = tmp / "portfolio.json"
        portfolio_path.write_text(
            json.dumps(
                {
                    "cash": 100000,
                    "positions": {
                        "000001.SZ": {"shares": 100, "avg_cost": 10, "buy_date": None},
                        "600000.SH": {"shares": 0, "avg_cost": 0, "buy_date": None, "strategy_status": "LONG"},
                    },
                }
            ),
            encoding="utf-8",
        )
        pool_path = tmp / "candidates.csv"
        captured_args = []

        def fake_update(args):
            captured_args.append(args)
            return 10, 0, 20, 0, output_path

        job = WeeklySelectionJob(
            portfolio_repository=PortfolioRepository(str(portfolio_path)),
            candidate_pool_repository=CandidatePoolRepository(str(pool_path)),
            args_factory=lambda now: "args",
            update_func=fake_update,
        )

        job(datetime(2026, 6, 28, 0, 30))

        with pool_path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = {row["symbol"]: row for row in csv.DictReader(f)}
        self.assertEqual(captured_args, ["args"])
        self.assertEqual(rows["000001.SZ"]["reason"], "weekly_selection;portfolio_position")
        self.assertEqual(rows["600000.SH"]["reason"], "portfolio_position")


class ConfigEnvTests(unittest.TestCase):
    def test_manual_weekly_selection_entry_uses_service_weekly_job(self):
        import run_weekly_selection as manual_weekly

        run_at = datetime(2026, 6, 28, 0, 30)
        config = {
            "paths": {
                "portfolio": "portfolio.json",
                "log_file": "logs/alerts.log",
            },
            "service": {
                "candidate_pool_path": "data/candidates.csv",
            },
            "selector": {
                "active_profile": "candidate_pool",
                "profiles": {
                    "candidate_pool": {
                        "type": "csv",
                        "config": {
                            "csv_path": "fallback_candidates.csv",
                        },
                    }
                },
            },
        }
        captured = {}

        class FakeWeeklySelectionJob:
            def __init__(self, portfolio_repository, candidate_pool_repository, args_factory):
                captured["portfolio_repository"] = portfolio_repository
                captured["candidate_pool_repository"] = candidate_pool_repository
                captured["args_factory"] = args_factory

            def __call__(self, now):
                captured["called_at"] = now

        with (
            patch.object(manual_weekly, "ensure_local_files") as ensure_local_files,
            patch.object(manual_weekly, "load_config", return_value=config),
            patch.object(manual_weekly, "setup_logging") as setup_logging,
            patch.object(manual_weekly, "PortfolioRepository", side_effect=lambda path: ("portfolio", path)),
            patch.object(manual_weekly, "CandidatePoolRepository", side_effect=lambda path: ("pool", path)),
            patch.object(manual_weekly, "WeeklySelectionJob", FakeWeeklySelectionJob),
        ):
            manual_weekly.run_weekly_selection(run_at)

        ensure_local_files.assert_called_once_with()
        setup_logging.assert_called_once_with("logs/alerts.log")
        self.assertEqual(captured["portfolio_repository"], ("portfolio", "portfolio.json"))
        self.assertEqual(captured["candidate_pool_repository"], ("pool", "data/candidates.csv"))
        self.assertEqual(captured["called_at"], run_at)
        weekly_args = captured["args_factory"](run_at)
        self.assertEqual(weekly_args.bar_worker_mode, "process")
        self.assertEqual(weekly_args.bar_workers, 4)

    def test_load_dotenv_reads_values_without_overriding_existing_environment(self):
        tmp = case_dir("dotenv")
        env_path = tmp / ".env"
        env_path.write_text(
            "\n".join(
                [
                    "SMTP_HOST=smtp.local",
                    'SMTP_PASSWORD="from_file"',
                    "SMTP_USERNAME=from_file@example.com",
                ]
            ),
            encoding="utf-8",
        )

        with patch.dict(
            "os.environ",
            {"SMTP_USERNAME": "from_environment@example.com"},
            clear=True,
        ):
            load_dotenv(str(env_path))

            import os

            self.assertEqual("smtp.local", os.environ["SMTP_HOST"])
            self.assertEqual("from_file", os.environ["SMTP_PASSWORD"])
            self.assertEqual("from_environment@example.com", os.environ["SMTP_USERNAME"])

    def test_apply_env_overrides_updates_email_config(self):
        config = {"email": {"smtp_host": "smtp.example.com", "recipients": ["old@example.com"]}}

        with patch.dict(
            "os.environ",
            {
                "SMTP_HOST": "smtp.local",
                "SMTP_PORT": "587",
                "SMTP_USERNAME": "user@example.com",
                "SMTP_PASSWORD": "secret",
                "SMTP_SENDER": "sender@example.com",
                "SMTP_RECIPIENTS": "one@example.com, two@example.com",
            },
            clear=True,
        ):
            apply_env_overrides(config)

        self.assertEqual("smtp.local", config["email"]["smtp_host"])
        self.assertEqual(587, config["email"]["smtp_port"])
        self.assertEqual("user@example.com", config["email"]["username"])
        self.assertEqual("secret", config["email"]["password"])
        self.assertEqual("sender@example.com", config["email"]["sender"])
        self.assertEqual(["one@example.com", "two@example.com"], config["email"]["recipients"])

    def test_run_loop_uses_interval_between_scans(self):
        import main as main_module

        class FakeRunner:
            portfolio_repository = None

            def __init__(self):
                self.calls = 0

            def run_once(self, as_of=None, at=None):
                self.calls += 1
                return 0

        runner = FakeRunner()
        sleep_calls = []

        def fake_sleep(seconds):
            sleep_calls.append(seconds)
            raise KeyboardInterrupt

        with (
            patch("main.prepare_runner", return_value=runner),
            patch("main.time.sleep", side_effect=fake_sleep),
        ):
            with self.assertRaises(KeyboardInterrupt):
                main_module.run_loop(dry_run=True, interval_seconds=60)

        self.assertEqual(runner.calls, 1)
        self.assertEqual(sleep_calls, [60])

    def test_build_intraday_runner_uses_candidate_pool_and_split_provider(self):
        import main as main_module

        tmp = case_dir("intraday_runner")
        portfolio_path = tmp / "portfolio.json"
        portfolio_path.write_text(json.dumps({"cash": 100000, "positions": {}}), encoding="utf-8")
        candidate_path = tmp / "candidates.csv"
        quote_provider = FakeMarketData([], [Quote("000001.SZ", datetime(2026, 1, 2, 10, 0), 10.5)])
        config = {
            "selector": {
                "active_profile": "rule_based",
                "profiles": {
                    "rule_based": {
                        "type": "rule_based",
                        "config": {
                            "universe_csv_path": str(tmp / "universe.csv"),
                        },
                    }
                },
            },
            "market_data": {
                "provider": "akshare",
                "daily_csv_path": str(tmp / "daily.csv"),
                "lookback_days": 220,
                "adjust": "qfq",
            },
            "service": {
                "candidate_pool_path": str(candidate_path),
                "intraday": {
                    "offline_root": str(tmp / "offline"),
                    "quote_provider": "akshare",
                },
            },
            "strategy": {
                "entry_window": 55,
                "exit_window": 20,
                "atr_window": 20,
                "account_equity": 1000000,
                "risk_per_trade": 0.01,
                "confirm_minutes": 0,
                "lot_size": 100,
                "stop_atr_multiple": 2.0,
            },
            "email": {
                "smtp_host": "smtp.example.com",
                "smtp_port": 465,
                "username": "user@example.com",
                "password": "secret",
                "sender": "user@example.com",
                "recipients": ["user@example.com"],
            },
            "paths": {
                "portfolio": str(portfolio_path),
                "signal_db": str(tmp / "signals.json"),
                "orders_dir": str(tmp / "orders"),
                "log_file": str(tmp / "alerts.log"),
            },
        }

        with patch("main.build_market_data", return_value=quote_provider) as build_market_data:
            runner = main_module.build_intraday_runner(config, dry_run=True)

        self.assertIsInstance(runner.selector, CsvStockSelector)
        self.assertEqual(runner.selector.csv_path, candidate_path)
        self.assertIsInstance(runner.market_data, SplitMarketDataProvider)
        self.assertIs(runner.market_data.quote_provider, quote_provider)
        self.assertEqual(build_market_data.call_args.kwargs["provider"], "akshare")


class EmailNotificationTests(unittest.TestCase):
    def test_selection_report_email_contains_before_after_and_excluded_lists(self):
        sender = FakeEmailSender()
        service = EmailNotificationService(sender)
        report = SelectionReport(
            as_of=date(2026, 6, 22),
            output_path=Path("selection_results/weekly_2026-06-22.csv"),
            before_trend_filter=[
                StockCandidate("000001.SZ", "Before"),
                StockCandidate("000002.SZ", "Active"),
            ],
            selected=[StockCandidate("000001.SZ", "Before")],
            excluded_by_active_trend=[StockCandidate("000002.SZ", "Active", "active_turtle_trend")],
        )

        service.send_selection_report(report)

        subject, body = sender.messages[0]
        self.assertIn("[选股报告] 2026-06-22 初筛=2 入选=1", subject)
        self.assertIn("趋势过滤前: 2", body)
        self.assertIn("趋势过滤后入选: 1", body)
        self.assertIn("因已有海龟趋势排除: 1", body)
        self.assertIn("000001.SZ Before", body)
        self.assertIn("000002.SZ Active", body)

    def test_selection_report_email_handles_empty_lists(self):
        sender = FakeEmailSender()
        service = EmailNotificationService(sender)
        report = SelectionReport(
            as_of=date(2026, 6, 22),
            output_path=Path("selection_results/weekly_2026-06-22.csv"),
            before_trend_filter=[],
            selected=[],
            excluded_by_active_trend=[],
        )

        service.send_selection_report(report)

        self.assertIn("(无)", sender.messages[0][1])

    def test_trade_signal_email_uses_common_notification_service(self):
        sender = FakeEmailSender()
        service = EmailNotificationService(sender)
        signal = Signal(
            symbol="000001.SZ",
            action="BUY",
            trade_date=date(2026, 1, 2),
            price=10.5,
            reason="breakout",
            risk_note="review",
            suggested_shares=1200,
            suggested_notional=24000,
            atr=0.8,
            stop_loss=18.4,
            risk_amount=1000,
        )

        service.send_trade_signal(signal)

        subject, body = sender.messages[0]
        self.assertIn("[交易提醒] BUY 000001.SZ 2026-01-02", subject)
        self.assertIn("触发原因: breakout", body)
        self.assertNotIn("风险提示:", body)
        self.assertIn("建议股数: 1200", body)
        self.assertIn("ATR: 0.8000", body)


class TradeGatewayTests(unittest.TestCase):
    def test_gateway_sends_email_and_writes_order_csv_once(self):
        tmp = case_dir("trade_gateway")
        sender = FakeEmailSender()
        gateway = AlertTradeGateway(
            notifier=EmailNotifier(sender),
            signal_store=SignalStore(str(tmp / "signals.json")),
            orders_dir=str(tmp / "orders"),
        )
        signal = Signal(
            symbol="000001.SZ",
            action="BUY",
            trade_date=date(2026, 1, 2),
            price=10.5,
            reason="test",
            risk_note="review",
            confirmed_at=datetime(2026, 1, 2, 10, 5),
            suggested_shares=1200,
            suggested_notional=12600,
            atr=0.8,
            stop_loss=8.9,
            risk_amount=1000,
        )

        first = gateway.submit_signal(signal)
        second = gateway.submit_signal(signal)

        order_file = tmp / "orders" / "orders_2026-01-02.csv"
        with order_file.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))

        self.assertEqual(first.status, "NEW")
        self.assertEqual(second.status, "DUPLICATE")
        self.assertEqual(len(sender.messages), 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["symbol"], "000001.SZ")
        self.assertEqual(rows[0]["suggested_shares"], "1200")
        self.assertEqual(rows[0]["suggested_notional"], "12600.00")
        self.assertEqual(rows[0]["atr"], "0.8000")
        self.assertEqual(rows[0]["stop_loss"], "8.9000")


class PortfolioRepositoryTests(unittest.TestCase):
    def test_portfolio_repository_loads_legacy_positions(self):
        tmp = case_dir("portfolio_legacy")
        path = tmp / "portfolio.json"
        path.write_text(
            json.dumps(
                {
                    "cash": 100000,
                    "positions": {
                        "000001.SZ": {
                            "shares": 0,
                            "avg_cost": 0,
                            "buy_date": None,
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        positions = PortfolioRepository(str(path)).load_positions()

        self.assertEqual(positions["000001.SZ"].strategy_status, "FLAT")
        self.assertIsNone(positions["000001.SZ"].strategy_entry_date)
        self.assertIsNone(positions["000001.SZ"].strategy_stop_loss)

    def test_portfolio_repository_applies_buy_and_sell_strategy_state(self):
        tmp = case_dir("portfolio_strategy_state")
        path = tmp / "portfolio.json"
        path.write_text(
            json.dumps({"cash": 100000, "positions": {}}),
            encoding="utf-8",
        )
        repository = PortfolioRepository(str(path))
        buy = Signal(
            symbol="000001.SZ",
            action="BUY",
            trade_date=date(2026, 1, 2),
            price=10.5,
            reason="breakout",
            stop_loss=8.5,
        )
        sell = Signal(
            symbol="000001.SZ",
            action="SELL",
            trade_date=date(2026, 1, 9),
            price=8.0,
            reason="breakdown",
        )

        bought = repository.apply_strategy_signal(buy)
        sold = repository.apply_strategy_signal(sell)
        raw = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(bought.strategy_status, "LONG")
        self.assertEqual(bought.strategy_entry_date, date(2026, 1, 2))
        self.assertEqual(bought.strategy_entry_price, 10.5)
        self.assertEqual(bought.strategy_stop_loss, 8.5)
        self.assertEqual(sold.strategy_status, "FLAT")
        self.assertEqual(raw["positions"]["000001.SZ"]["strategy_stop_loss"], 8.5)
        self.assertEqual(raw["positions"]["000001.SZ"]["strategy_exit_date"], "2026-01-09")


class WebAppTests(unittest.TestCase):
    def test_tracked_symbols_service_merges_candidates_positions_and_latest_bar(self):
        tmp = case_dir("web_app_service")
        candidates_path = tmp / "candidates.csv"
        portfolio_path = tmp / "portfolio.json"
        offline_root = tmp / "offline"
        candidates_path.write_text(
            "symbol,name,reason,status\n"
            "000001.SZ,Ping An,weekly_selection,\n"
            "600000.SH,Pudong,portfolio_position,\n",
            encoding="utf-8",
        )
        portfolio_path.write_text(
            json.dumps(
                {
                    "cash": 100000,
                    "positions": {
                        "600000.SH": {
                            "shares": 1000,
                            "avg_cost": 12.3,
                            "buy_date": "2026-06-18",
                            "strategy_status": "LONG",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        store = OfflineDataStore(str(offline_root))
        store.save_bars(
            "600000.SH",
            [
                Bar("600000.SH", date(2026, 6, 30), 12.0, 12.8, 11.9, 12.5, 1000, 12500),
                Bar("600000.SH", date(2026, 7, 1), 12.5, 12.9, 12.2, 12.7, 1000, 12700),
            ],
        )

        items = TrackedSymbolsService(
            str(candidates_path),
            str(portfolio_path),
            str(offline_root),
        ).list_tracked_symbols()

        self.assertEqual([item["symbol"] for item in items], ["600000.SH", "000001.SZ"])
        self.assertEqual(items[0]["position_shares"], 1000)
        self.assertEqual(items[0]["strategy_status"], "LONG")
        self.assertEqual(items[0]["latest_trade_date"], "2026-07-01")
        self.assertEqual(items[0]["latest_close"], 12.7)
        self.assertEqual(items[0]["tracked_sources"], ["candidate_pool", "portfolio"])
        self.assertEqual(items[1]["reason"], "weekly_selection")

    def test_tracked_symbols_service_loads_limited_daily_bars(self):
        tmp = case_dir("web_app_bars")
        offline_root = tmp / "offline"
        store = OfflineDataStore(str(offline_root))
        store.save_bars(
            "000001.SZ",
            [
                Bar("000001.SZ", date(2026, 6, 27), 10.0, 10.5, 9.9, 10.2, 1000, 10200),
                Bar("000001.SZ", date(2026, 6, 30), 10.2, 10.6, 10.1, 10.4, 1000, 10400),
                Bar("000001.SZ", date(2026, 7, 1), 10.4, 10.9, 10.3, 10.8, 1000, 10800),
            ],
        )

        payload = TrackedSymbolsService(
            str(tmp / "missing_candidates.csv"),
            str(tmp / "missing_portfolio.json"),
            str(offline_root),
        ).load_daily_bars("000001.SZ", limit=2)

        self.assertEqual(payload["symbol"], "000001.SZ")
        self.assertEqual([bar["date"] for bar in payload["bars"]], ["2026-06-30", "2026-07-01"])

    def test_tracked_symbols_service_adds_strategy_overlay_and_switches_lines(self):
        tmp = case_dir("web_app_overlay")
        offline_root = tmp / "offline"
        store = OfflineDataStore(str(offline_root))
        store.save_bars("000001.SZ", make_strategy_overlay_bars())

        payload = TrackedSymbolsService(
            str(tmp / "missing_candidates.csv"),
            str(tmp / "missing_portfolio.json"),
            str(offline_root),
            entry_window=3,
            exit_window=2,
        ).load_daily_bars("000001.SZ", limit=0)

        overlay = payload["strategy_overlay"]
        points = overlay["points"]

        self.assertEqual(len(points), len(payload["bars"]))
        self.assertEqual(overlay["trigger_basis"], "daily_high_low_proxy")
        self.assertEqual(points[0]["strategy_state"], "insufficient_history")
        self.assertEqual(points[3]["active_line_type"], "exit")
        self.assertEqual(points[3]["entry_line"], 10.0)
        self.assertEqual(points[3]["exit_line"], 8.0)
        self.assertEqual(points[4]["strategy_state"], "active_trend")
        self.assertEqual(points[5]["strategy_state"], "waiting_entry")
        self.assertEqual(points[5]["active_line_type"], "entry")
        self.assertEqual(points[5]["exit_line"], 8.0)
        self.assertEqual(overlay["current_state"], "waiting_entry")
        self.assertIn("3日高点入场线", overlay["current_label"])

    def test_tracked_symbols_service_uses_full_history_when_limiting_overlay_output(self):
        tmp = case_dir("web_app_overlay_limit")
        offline_root = tmp / "offline"
        store = OfflineDataStore(str(offline_root))
        store.save_bars("000001.SZ", make_strategy_overlay_bars())

        payload = TrackedSymbolsService(
            str(tmp / "missing_candidates.csv"),
            str(tmp / "missing_portfolio.json"),
            str(offline_root),
            entry_window=3,
            exit_window=2,
        ).load_daily_bars("000001.SZ", limit=2)

        points = payload["strategy_overlay"]["points"]
        self.assertEqual([bar["date"] for bar in payload["bars"]], ["2026-01-05", "2026-01-06"])
        self.assertEqual([point["date"] for point in points], ["2026-01-05", "2026-01-06"])
        self.assertEqual(points[0]["strategy_state"], "active_trend")
        self.assertEqual(points[0]["exit_line"], 8.0)
        self.assertEqual(points[1]["strategy_state"], "waiting_entry")
        self.assertEqual(points[1]["entry_line"], 11.0)

    def test_tracked_symbols_service_rejects_invalid_symbol(self):
        tmp = case_dir("web_app_invalid_symbol")
        service = TrackedSymbolsService(
            str(tmp / "missing_candidates.csv"),
            str(tmp / "missing_portfolio.json"),
            str(tmp / "offline"),
        )

        with self.assertRaises(ValueError):
            service.load_daily_bars("../etc/passwd")

    def test_resolve_static_root_requires_index_when_explicit_dir_is_given(self):
        tmp = case_dir("web_static_root")
        static_dir = tmp / "dist"
        static_dir.mkdir()

        with self.assertRaises(ValueError):
            resolve_static_root(str(static_dir))

        (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
        self.assertEqual(resolve_static_root(str(static_dir)), static_dir.resolve())

    def test_resolve_static_file_uses_spa_fallback_and_blocks_traversal(self):
        tmp = case_dir("web_static_file")
        static_dir = tmp / "dist"
        assets_dir = static_dir / "assets"
        assets_dir.mkdir(parents=True)
        (static_dir / "index.html").write_text("<html>app</html>", encoding="utf-8")
        (assets_dir / "main.js").write_text("console.log('ok')", encoding="utf-8")

        resolved_root = static_dir.resolve()
        self.assertEqual(resolve_static_file(resolved_root, "/"), resolved_root / "index.html")
        self.assertEqual(resolve_static_file(resolved_root, "/assets/main.js"), resolved_root / "assets" / "main.js")
        self.assertEqual(resolve_static_file(resolved_root, "/tracked/600000.SH"), resolved_root / "index.html")
        self.assertIsNone(resolve_static_file(resolved_root, "/assets/missing.js"))
        self.assertIsNone(resolve_static_file(resolved_root, "/../../etc/passwd"))


class IntegrationTests(unittest.TestCase):
    def test_runner_allows_modules_to_be_swapped(self):
        tmp = case_dir("integration")
        candidate = StockCandidate("000001.SZ")
        start = datetime(2026, 1, 2, 10, 0)
        sender = FakeEmailSender()
        runner = Runner(
            selector=FakeSelector([candidate]),
            market_data=FakeMarketData(
                bars=make_atr_bars(count=56, high=10.0, low=9.0, close=9.5),
                quotes=[
                    Quote("000001.SZ", start, 10.5),
                    Quote("000001.SZ", start + timedelta(minutes=5), 10.6),
                ],
            ),
            strategy=TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0),
            trade_gateway=AlertTradeGateway(
                notifier=EmailNotifier(sender),
                signal_store=SignalStore(str(tmp / "signals.json")),
                orders_dir=str(tmp / "orders"),
            ),
            positions={},
        )

        first = runner.run_once(as_of=date(2026, 1, 2), at=start)
        second = runner.run_once(as_of=date(2026, 1, 2), at=start + timedelta(minutes=5))

        self.assertEqual(first, 1)
        self.assertEqual(second, 0)
        self.assertEqual(len(sender.messages), 1)

    def test_runner_writes_portfolio_state_after_buy_signal(self):
        tmp = case_dir("integration_portfolio_buy")
        portfolio_path = tmp / "portfolio.json"
        portfolio_path.write_text(
            json.dumps({"cash": 100000, "positions": {}}),
            encoding="utf-8",
        )
        repository = PortfolioRepository(str(portfolio_path))
        candidate = StockCandidate("000001.SZ")
        start = datetime(2026, 1, 2, 10, 0)
        runner = Runner(
            selector=FakeSelector([candidate]),
            market_data=FakeMarketData(
                bars=make_atr_bars(count=56, high=10.0, low=9.0, close=9.5),
                quotes=[Quote("000001.SZ", start, 10.5)],
            ),
            strategy=TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0),
            trade_gateway=AlertTradeGateway(
                notifier=EmailNotifier(FakeEmailSender()),
                signal_store=SignalStore(str(tmp / "signals.json")),
                orders_dir=str(tmp / "orders"),
            ),
            positions=repository.load_positions(),
            portfolio_repository=repository,
        )

        emitted = runner.run_once(as_of=date(2026, 1, 2), at=start)
        positions = repository.load_positions()

        self.assertEqual(emitted, 1)
        self.assertEqual(positions["000001.SZ"].strategy_status, "LONG")
        self.assertEqual(positions["000001.SZ"].strategy_entry_price, 10.5)
        self.assertEqual(positions["000001.SZ"].strategy_stop_loss, 8.5)

    def test_runner_scans_existing_strategy_positions_for_sell_signals(self):
        tmp = case_dir("integration_portfolio_sell_scan")
        start = datetime(2026, 1, 2, 10, 0)
        sender = FakeEmailSender()
        runner = Runner(
            selector=FakeSelector([]),
            market_data=FakeMarketData(
                bars=make_atr_bars(count=56, high=10.0, low=8.0, close=9.5),
                quotes=[Quote("000001.SZ", start, 7.5)],
            ),
            strategy=TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0),
            trade_gateway=AlertTradeGateway(
                notifier=EmailNotifier(sender),
                signal_store=SignalStore(str(tmp / "signals.json")),
                orders_dir=str(tmp / "orders"),
            ),
            positions={"000001.SZ": Position("000001.SZ", strategy_status="LONG")},
        )

        emitted = runner.run_once(as_of=date(2026, 1, 2), at=start)

        self.assertEqual(emitted, 1)
        self.assertEqual(len(sender.messages), 1)
        self.assertIn("SELL 000001.SZ", sender.messages[0][0])

    def test_runner_deduplicates_selected_existing_positions(self):
        tmp = case_dir("integration_portfolio_scan_dedupe")
        candidate = StockCandidate("000001.SZ")
        start = datetime(2026, 1, 2, 10, 0)

        class CountingQuoteMarketData(CountingMarketData):
            def get_quote(self, symbol: str, at: datetime | None = None):
                return Quote(symbol, at or start, 8.5)

        market_data = CountingQuoteMarketData({"000001.SZ": make_atr_bars(count=56, high=10.0, low=8.0, close=9.5)})
        runner = Runner(
            selector=FakeSelector([candidate]),
            market_data=market_data,
            strategy=TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0),
            trade_gateway=AlertTradeGateway(
                notifier=EmailNotifier(FakeEmailSender()),
                signal_store=SignalStore(str(tmp / "signals.json")),
                orders_dir=str(tmp / "orders"),
            ),
            positions={"000001.SZ": Position("000001.SZ", strategy_status="LONG")},
        )

        emitted = runner.run_once(as_of=date(2026, 1, 2), at=start)

        self.assertEqual(emitted, 0)
        self.assertEqual(market_data.calls, ["000001.SZ"])

    def test_runner_dry_run_does_not_write_portfolio_state(self):
        tmp = case_dir("integration_portfolio_dry_run")
        portfolio_path = tmp / "portfolio.json"
        portfolio_path.write_text(
            json.dumps({"cash": 100000, "positions": {}}),
            encoding="utf-8",
        )
        repository = PortfolioRepository(str(portfolio_path))
        candidate = StockCandidate("000001.SZ")
        start = datetime(2026, 1, 2, 10, 0)
        runner = Runner(
            selector=FakeSelector([candidate]),
            market_data=FakeMarketData(
                bars=make_atr_bars(count=56, high=10.0, low=9.0, close=9.5),
                quotes=[Quote("000001.SZ", start, 10.5)],
            ),
            strategy=TurtleStrategyEngine(55, 20, 20, 0.01, confirm_minutes=0),
            trade_gateway=AlertTradeGateway(
                notifier=EmailNotifier(FakeEmailSender()),
                signal_store=SignalStore(str(tmp / "signals.json")),
                orders_dir=str(tmp / "orders"),
                dry_run=True,
            ),
            positions=repository.load_positions(),
            portfolio_repository=repository,
        )

        emitted = runner.run_once(as_of=date(2026, 1, 2), at=start)
        positions = repository.load_positions()

        self.assertEqual(emitted, 1)
        self.assertNotIn("000001.SZ", positions)


if __name__ == "__main__":
    unittest.main()
