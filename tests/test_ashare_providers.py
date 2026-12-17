from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event as ThreadEvent
from time import monotonic
import unittest
from unittest.mock import patch

from vnpy.event import EVENT_TIMER, Event, EventEngine
from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.event import EVENT_CONTRACT, EVENT_TICK
from vnpy.trader.object import HistoryRequest, SubscribeRequest, TickData

from vnpy_ashare.base import UniverseData
from vnpy_ashare.datafeed import AshareDatafeed
from vnpy_ashare.gateway import AshareMarketGateway
from vnpy_ashare.provider import (
    AkshareMarketDataProvider,
    AkshareUniverseProvider,
    CsvMarketDataProvider,
    EastmoneyMarketDataProvider,
    EastmoneyUniverseProvider,
    FallbackMarketDataProvider,
    FallbackUniverseProvider,
    TencentMarketCapProvider,
)
from vnpy_ashare.utility import CHINA_TZ
from vnpy_ashare.store import AshareStateStore


class QuoteFallbackClient:
    def __init__(self, successful_source: str | None) -> None:
        self.successful_source = successful_source
        self.calls: list[str] = []

    def _use(self, name: str, value: list[dict]) -> list[dict]:
        self.calls.append(name)
        if self.successful_source != name:
            raise RuntimeError(f"{name} unavailable")
        return value

    def stock_zh_a_spot_em(self):
        return self._use(
            "stock_zh_a_spot_em",
            [
                {
                    "代码": "000001",
                    "最新价": 10.1,
                    "今开": 10.0,
                    "最高": 10.3,
                    "最低": 9.9,
                    "成交量": 100,
                    "成交额": 1_010,
                }
            ],
        )

    def stock_zh_a_minute(self, **kwargs):
        del kwargs
        return self._use(
            "stock_zh_a_minute",
            [
                {
                    "day": "2026-01-02 10:01:00",
                    "open": 10.0,
                    "high": 10.4,
                    "low": 9.9,
                    "close": 10.2,
                    "volume": 200,
                }
            ],
        )

    def stock_zh_a_spot(self):
        return self._use(
            "stock_zh_a_spot",
            [
                {
                    "代码": "000001",
                    "最新价": 10.3,
                    "今开": 10.0,
                    "最高": 10.5,
                    "最低": 9.8,
                    "成交量": 300,
                }
            ],
        )

    def stock_zh_a_tick_tx_js(self, **kwargs):
        del kwargs
        return self._use("stock_zh_a_tick_tx_js", [{"成交价格": 10.4, "成交量": 400}])

    def stock_individual_spot_xq(self, **kwargs):
        del kwargs
        return self._use(
            "stock_individual_spot_xq",
            [
                {"item": "现价", "value": 10.5},
                {"item": "今开", "value": 10.0},
                {"item": "最高", "value": 10.6},
                {"item": "最低", "value": 9.8},
                {"item": "成交量", "value": 500},
            ],
        )


class HistoryClient:
    def __init__(self, fail_sina: bool = False) -> None:
        self.fail_sina = fail_sina
        self.daily_calls = 0
        self.hist_calls = 0

    def stock_zh_a_daily(self, **kwargs):
        del kwargs
        self.daily_calls += 1
        if self.fail_sina:
            raise RuntimeError("sina unavailable")
        return [
            {
                "date": "2026-01-02",
                "open": 9,
                "high": 10,
                "low": 8,
                "close": 9.5,
                "volume": 100,
                "amount": 950,
            }
        ]

    def stock_zh_a_hist(self, **kwargs):
        del kwargs
        self.hist_calls += 1
        return [
            {
                "日期": "2026-01-02",
                "开盘": 9,
                "最高": 10,
                "最低": 8,
                "收盘": 9.5,
                "成交量": 100,
                "成交额": 950,
            }
        ]


class FakeResponse:
    def __init__(self, payload: dict, text: str = "") -> None:
        self.payload = payload
        self.text = text

    def raise_for_status(self) -> None:
        return

    def json(self) -> dict:
        return self.payload


class EastmoneySession:
    def get(self, url: str, **kwargs) -> FakeResponse:
        del kwargs
        if "kline" in url:
            return FakeResponse(
                {"rc": 0, "data": {"klines": ["2026-01-02,9,9.5,10,8,100,950"]}}
            )
        return FakeResponse(
            {
                "rc": 0,
                "data": {
                    "diff": [
                        {
                            "f12": "000001",
                            "f14": "A",
                            "f2": 10.1,
                            "f5": 100,
                            "f6": 1010,
                            "f15": 10.3,
                            "f16": 9.9,
                            "f17": 10,
                            "f18": 9.8,
                        }
                    ]
                },
            }
        )


class FailingProvider:
    def load_bars(self, symbol, exchange, start, end):
        del symbol, exchange, start, end
        raise RuntimeError("primary failed")

    def get_tick(self, symbol, exchange, at=None):
        del symbol, exchange, at
        raise RuntimeError("primary failed")


class ProviderTests(unittest.TestCase):
    def test_csv_and_offline_csv_map_native_fields_consistently(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            aggregate = root / "daily.csv"
            aggregate.write_text(
                "date,symbol,open,high,low,close,volume,amount\n"
                "2026-01-02,000001.SZ,9,10,8,9.5,100,950\n",
                encoding="utf-8",
            )
            provider = CsvMarketDataProvider(aggregate)
            bars = provider.load_bars(
                "000001", Exchange.SZSE, date(2026, 1, 1), date(2026, 1, 3)
            )
            tick = provider.get_tick("000001", Exchange.SZSE)
            self.assertEqual((bars[0].close_price, bars[0].turnover), (9.5, 950))
            self.assertEqual((tick.last_price, tick.volume), (9.5, 100))

            offline = root / "offline" / "daily_bars"
            offline.mkdir(parents=True)
            offline.joinpath("000001.SZ.csv").write_text(
                aggregate.read_text(encoding="utf-8"), encoding="utf-8"
            )
            self.assertEqual(
                CsvMarketDataProvider(root / "offline")
                .load_bars("000001", Exchange.SZSE, date(2026, 1, 1), date(2026, 1, 3))[
                    0
                ]
                .close_price,
                9.5,
            )

    def test_akshare_history_uses_sina_then_eastmoney_and_volume_units(self) -> None:
        sina = HistoryClient()
        provider = AkshareMarketDataProvider(ak_client=sina)
        bars = provider.load_bars(
            "000001", Exchange.SZSE, date(2026, 1, 1), date(2026, 1, 3)
        )
        self.assertEqual(
            (sina.daily_calls, sina.hist_calls, bars[0].volume), (1, 0, 100)
        )

        fallback = HistoryClient(fail_sina=True)
        provider = AkshareMarketDataProvider(ak_client=fallback)
        bars = provider.load_bars(
            "000001", Exchange.SZSE, date(2026, 1, 1), date(2026, 1, 3)
        )
        self.assertEqual(
            (fallback.daily_calls, fallback.hist_calls, bars[0].volume), (1, 1, 10_000)
        )

    def test_all_akshare_quote_fallback_positions(self) -> None:
        order = [
            "stock_zh_a_spot_em",
            "stock_zh_a_minute",
            "stock_zh_a_spot",
            "stock_zh_a_tick_tx_js",
            "stock_individual_spot_xq",
        ]
        prices = [10.1, 10.2, 10.3, 10.4, 10.5]
        for index, successful in enumerate(order):
            with self.subTest(source=successful):
                client = QuoteFallbackClient(successful)
                tick = AkshareMarketDataProvider(ak_client=client).get_tick(
                    "000001",
                    Exchange.SZSE,
                    datetime(2026, 1, 2, 10, 0, tzinfo=CHINA_TZ),
                )
                self.assertEqual(client.calls, order[: index + 1])
                self.assertEqual(tick.last_price, prices[index])
                self.assertEqual(tick.vt_symbol, "000001.SZSE")

    def test_all_akshare_quote_sources_failed_has_diagnostics(self) -> None:
        with self.assertRaises(RuntimeError) as caught:
            AkshareMarketDataProvider(ak_client=QuoteFallbackClient(None)).get_tick(
                "000001", Exchange.SZSE
            )
        for source in (
            "stock_zh_a_spot_em",
            "stock_zh_a_minute",
            "stock_zh_a_spot",
            "stock_zh_a_tick_tx_js",
            "stock_individual_spot_xq",
        ):
            self.assertIn(source, str(caught.exception))

    def test_eastmoney_history_and_quote_map_to_same_native_shape(self) -> None:
        provider = EastmoneyMarketDataProvider(session=EastmoneySession())
        bars = provider.load_bars(
            "000001", Exchange.SZSE, date(2026, 1, 1), date(2026, 1, 3)
        )
        tick = provider.get_tick("000001", Exchange.SZSE)
        self.assertEqual((bars[0].volume, bars[0].turnover), (10_000, 950))
        self.assertEqual((tick.last_price, tick.turnover), (10.1, 1010))

    def test_outer_provider_fallback_covers_bars_and_ticks(self) -> None:
        secondary = EastmoneyMarketDataProvider(session=EastmoneySession())
        provider = FallbackMarketDataProvider(FailingProvider(), secondary)
        self.assertEqual(
            provider.load_bars(
                "000001", Exchange.SZSE, date(2026, 1, 1), date(2026, 1, 3)
            )[0].close_price,
            9.5,
        )
        self.assertEqual(provider.get_tick("000001", Exchange.SZSE).last_price, 10.1)

    def test_empty_history_also_uses_outer_fallback(self) -> None:
        class EmptyProvider(FailingProvider):
            def load_bars(self, symbol, exchange, start, end):
                del symbol, exchange, start, end
                return []

        secondary = EastmoneyMarketDataProvider(session=EastmoneySession())
        bars = FallbackMarketDataProvider(EmptyProvider(), secondary).load_bars(
            "000001", Exchange.SZSE, date(2026, 1, 1), date(2026, 1, 3)
        )
        self.assertEqual(bars[0].close_price, 9.5)

    def test_datafeed_rejects_non_daily_and_maps_history_request(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "daily.csv"
            path.write_text(
                "date,symbol,open,high,low,close,volume,amount\n"
                "2026-01-02,000001.SZ,9,10,8,9.5,100,950\n",
                encoding="utf-8",
            )
            feed = AshareDatafeed(CsvMarketDataProvider(path))
            daily = feed.query_bar_history(
                HistoryRequest(
                    "000001",
                    Exchange.SZSE,
                    datetime(2026, 1, 1, tzinfo=CHINA_TZ),
                    datetime(2026, 1, 3, tzinfo=CHINA_TZ),
                    Interval.DAILY,
                )
            )
            minute = feed.query_bar_history(
                HistoryRequest(
                    "000001",
                    Exchange.SZSE,
                    datetime(2026, 1, 1, tzinfo=CHINA_TZ),
                    datetime(2026, 1, 3, tzinfo=CHINA_TZ),
                    Interval.MINUTE,
                ),
                output=lambda message: None,
            )
            self.assertEqual(len(daily), 1)
            self.assertEqual(minute, [])

    def test_akshare_universe_maps_all_three_exchanges(self) -> None:
        class Client:
            def stock_info_a_code_name(self):
                return [
                    {"code": "600000", "name": "SH"},
                    {"code": "000001", "name": "SZ"},
                    {"code": "430001", "name": "BJ"},
                ]

        exchanges = [
            item.exchange
            for item in AkshareUniverseProvider(
                Client(), enrich_market_cap=False
            ).load_universe()
        ]
        self.assertEqual(exchanges, [Exchange.SSE, Exchange.SZSE, Exchange.BSE])

    def test_market_cap_primary_and_tencent_missing_item_fallback(self) -> None:
        records = [
            UniverseData("600000", Exchange.SSE, "SH"),
            UniverseData("000001", Exchange.SZSE, "SZ"),
        ]

        class EastmoneyCapSession:
            def get(self, url: str, **kwargs) -> FakeResponse:
                del url, kwargs
                return FakeResponse(
                    {
                        "rc": 0,
                        "data": {
                            "diff": [
                                {
                                    "f12": "600000",
                                    "f14": "SH",
                                    "f20": 30_000_000_000,
                                }
                            ]
                        },
                    }
                )

        class TencentCapSession:
            def get(self, url: str, **kwargs) -> FakeResponse:
                del url, kwargs
                fields = [""] * 46
                fields[1] = "SZ"
                fields[45] = "250"
                return FakeResponse({}, f'v_sz000001="{"~".join(fields)}";')

        provider = FallbackUniverseProvider(
            EastmoneyUniverseProvider(session=EastmoneyCapSession()),
            TencentMarketCapProvider(session=TencentCapSession()),
        )
        updated = provider.load_market_caps(records)
        caps = {item.vt_symbol: item.market_cap for item in updated}
        self.assertEqual(caps["600000.SSE"], 30_000_000_000)
        self.assertEqual(caps["000001.SZSE"], 25_000_000_000)

    def test_akshare_suspension_detector_preserves_legacy_zero_volume_rule(
        self,
    ) -> None:
        class Response:
            text = (
                'var hq_str_sz000001="A,0,10,10,0,0,0,0,0,0,'
                + ",".join("0" for _ in range(20))
                + ',2026-01-02,15:00:00,00";'
            )

        provider = AkshareMarketDataProvider(ak_client=HistoryClient())
        with patch("vnpy_ashare.provider.requests.get", return_value=Response()):
            reason = provider.suspended_reason(
                "000001", Exchange.SZSE, date(2026, 1, 2)
            )
        self.assertIn("no trading", reason or "")


class MarketGatewayTests(unittest.TestCase):
    def test_contracts_and_quote_polling_do_not_block_timer_handler(self) -> None:
        class BlockingProvider:
            def __init__(self) -> None:
                self.started = ThreadEvent()
                self.release = ThreadEvent()

            def load_bars(self, symbol, exchange, start, end):
                del symbol, exchange, start, end
                return []

            def get_tick(self, symbol, exchange, at=None):
                self.started.set()
                self.release.wait(2)
                return TickData(
                    "ASHARE_MD",
                    symbol,
                    exchange,
                    at or datetime.now(CHINA_TZ),
                    last_price=10,
                )

        with TemporaryDirectory() as temp:
            store = AshareStateStore(Path(temp) / "state.db")
            store.save_universe(
                [UniverseData("000001", Exchange.SZSE, "A", 30_000_000_000)]
            )
            provider = BlockingProvider()
            events = EventEngine(interval=0.01)
            contracts = []
            ticks = []
            events.register(EVENT_CONTRACT, lambda event: contracts.append(event.data))
            events.register(EVENT_TICK, lambda event: ticks.append(event.data))
            events.start()
            gateway = AshareMarketGateway(
                events, "ASHARE_MD", provider=provider, store=store
            )
            try:
                gateway.connect(
                    {
                        "quote_interval_seconds": 0,
                        "sessions": "00:00-23:59",
                    }
                )
                gateway.subscribe(SubscribeRequest("000001", Exchange.SZSE))
                started = monotonic()
                with patch("vnpy_ashare.gateway.market.datetime") as clock:
                    clock.now.return_value = datetime(
                        2026, 1, 5, 10, 0, tzinfo=CHINA_TZ
                    )
                    gateway.process_timer_event(Event(EVENT_TIMER))
                self.assertLess(monotonic() - started, 0.1)
                self.assertTrue(provider.started.wait(1))
                provider.release.set()
                assert gateway.poll_future is not None
                gateway.poll_future.result(2)
                for _ in range(100):
                    if contracts and ticks:
                        break
                    ThreadEvent().wait(0.01)
                self.assertEqual(contracts[0].vt_symbol, "000001.SZSE")
                self.assertEqual(ticks[0].last_price, 10)
            finally:
                provider.release.set()
                gateway.close()
                events.stop()


if __name__ == "__main__":
    unittest.main()
