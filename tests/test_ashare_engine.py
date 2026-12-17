from concurrent.futures import ThreadPoolExecutor
from copy import copy
import csv
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event as ThreadEvent
from time import monotonic, sleep
import unittest

from vnpy.event import EventEngine
from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.database import BarOverview, BaseDatabase, TickOverview
from vnpy.trader.object import BarData, OrderRequest, TickData

from vnpy_ashare.base import (
    EMAIL_GATEWAY_NAME,
    MARKET_GATEWAY_NAME,
    CandidateData,
    SelectionSnapshot,
    UniverseData,
)
from vnpy_ashare.config import DEFAULT_APP_SETTINGS, deep_merge, migrate_legacy_config
from vnpy_ashare.engine import AshareTurtleEngine
from vnpy_ashare.gateway import AshareMarketGateway, EmailAlertGateway
from vnpy_ashare.store import AshareStateStore
from vnpy_ashare.utility import CHINA_TZ, daily_bar


class MemoryDatabase(BaseDatabase):
    def __init__(self) -> None:
        self.bars: dict[tuple[str, Exchange, Interval], list[BarData]] = {}

    def save_bar_data(self, bars: list[BarData], stream: bool = False) -> bool:
        del stream
        for bar in bars:
            key = (bar.symbol, bar.exchange, bar.interval or Interval.DAILY)
            values = {item.datetime: item for item in self.bars.get(key, [])}
            values[bar.datetime] = copy(bar)
            self.bars[key] = sorted(values.values(), key=lambda item: item.datetime)
        return True

    def save_tick_data(self, ticks: list[TickData], stream: bool = False) -> bool:
        del ticks, stream
        return True

    def load_bar_data(
        self,
        symbol: str,
        exchange: Exchange,
        interval: Interval,
        start: datetime,
        end: datetime,
    ) -> list[BarData]:
        return [
            copy(bar)
            for bar in self.bars.get((symbol, exchange, interval), [])
            if start <= bar.datetime <= end
        ]

    def load_tick_data(
        self, symbol: str, exchange: Exchange, start: datetime, end: datetime
    ) -> list[TickData]:
        del symbol, exchange, start, end
        return []

    def delete_bar_data(
        self, symbol: str, exchange: Exchange, interval: Interval
    ) -> int:
        return len(self.bars.pop((symbol, exchange, interval), []))

    def delete_tick_data(self, symbol: str, exchange: Exchange) -> int:
        del symbol, exchange
        return 0

    def get_bar_overview(self) -> list[BarOverview]:
        result: list[BarOverview] = []
        for (symbol, exchange, interval), bars in self.bars.items():
            if bars:
                result.append(
                    BarOverview(
                        symbol=symbol,
                        exchange=exchange,
                        interval=interval,
                        count=len(bars),
                        start=bars[0].datetime,
                        end=bars[-1].datetime,
                    )
                )
        return result

    def get_tick_overview(self) -> list[TickOverview]:
        return []


def selector_bars() -> list[BarData]:
    bars: list[BarData] = []
    count = 121
    for index in range(count):
        if index < count - 50:
            close, high, low = 10.0, 10.5, 9.5
        elif index < count - 10:
            close, high, low = 12.0, 12.5, 11.8
        else:
            close, high, low = 13.0, 13.5, 12.5
        if index < count - 55:
            high = 14.0
        bars.append(
            daily_bar(
                symbol="000001",
                exchange=Exchange.SZSE,
                trade_date=date(2025, 1, 1) + timedelta(days=index),
                open_price=close,
                high_price=high,
                low_price=low,
                close_price=close,
                volume=1_000_000,
                turnover=600_000_000,
                gateway_name="TEST",
            )
        )
    return bars


def turtle_bars() -> list[BarData]:
    return [
        daily_bar(
            symbol="000001",
            exchange=Exchange.SZSE,
            trade_date=date(2025, 11, 1) + timedelta(days=index),
            open_price=9.5,
            high_price=10,
            low_price=9,
            close_price=9.5,
            volume=1_000_000,
            turnover=9_500_000,
            gateway_name="TEST",
        )
        for index in range(56)
    ]


class FakeMarketProvider:
    def __init__(self, bars: list[BarData]) -> None:
        self.bars = bars

    def load_bars(self, symbol, exchange, start, end):
        del symbol, exchange
        return [copy(bar) for bar in self.bars if start <= bar.datetime.date() <= end]

    def get_tick(self, symbol, exchange, at=None):
        return TickData(
            symbol=symbol,
            exchange=exchange,
            datetime=at or datetime.now(CHINA_TZ),
            last_price=10.5,
            gateway_name=MARKET_GATEWAY_NAME,
        )


class FakeUniverseProvider:
    def __init__(self) -> None:
        self.records = [UniverseData("000001", Exchange.SZSE, "Normal", 30_000_000_000)]

    def load_universe(self):
        return self.records

    def load_market_caps(self, records):
        return records


class FailingUniverseProvider(FakeUniverseProvider):
    def load_universe(self):
        raise RuntimeError("universe unavailable")


class BlockingUniverseProvider(FakeUniverseProvider):
    def __init__(self) -> None:
        super().__init__()
        self.started = ThreadEvent()
        self.release = ThreadEvent()

    def load_universe(self):
        self.started.set()
        self.release.wait(2)
        return super().load_universe()


class FakeSmtp:
    messages: list = []

    def __init__(self, server: str, port: int) -> None:
        del server, port

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        del exc_type, exc, traceback

    def login(self, username: str, password: str) -> None:
        del username, password

    def send_message(self, message) -> None:
        self.messages.append(message)


class FakeMainEngine:
    def __init__(self) -> None:
        self.gateways = {}
        self.logs: list[str] = []

    def get_gateway(self, name: str):
        return self.gateways.get(name)

    def send_order(self, request: OrderRequest, gateway_name: str) -> str:
        return self.gateways[gateway_name].send_order(request)

    def write_log(self, message: str, source: str = "") -> None:
        self.logs.append(f"{source}:{message}")

    def send_notification(self, content: str, subject: str | None = None) -> None:
        self.logs.append(f"notification:{subject}:{content}")


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeSmtp.messages = []
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = AshareStateStore(self.root / "state.db")
        self.database = MemoryDatabase()
        self.events = EventEngine(interval=0.01)
        self.events.start()
        self.main = FakeMainEngine()
        self.market_gateway = AshareMarketGateway(
            self.events,
            MARKET_GATEWAY_NAME,
            provider=FakeMarketProvider(selector_bars()),
            store=self.store,
        )
        self.email_gateway = EmailAlertGateway(
            self.events,
            EMAIL_GATEWAY_NAME,
            store=self.store,
            smtp_factory=FakeSmtp,
        )
        self.main.gateways = {
            MARKET_GATEWAY_NAME: self.market_gateway,
            EMAIL_GATEWAY_NAME: self.email_gateway,
        }
        settings = deep_merge(
            DEFAULT_APP_SETTINGS,
            {
                "selection": {"output_dir": str(self.root / "selections")},
                "strategy": {"account_equity": 100_000},
                "service": {"bootstrap_workers": 2},
                "email_gateway": {
                    "orders_dir": str(self.root / "orders"),
                    "smtp_server": "smtp.test",
                    "smtp_sender": "from@test",
                    "smtp_receiver": "to@test",
                },
            },
        )
        self.engine = AshareTurtleEngine(
            self.main,  # type: ignore[arg-type]
            self.events,
            settings=settings,
            store=self.store,
            database=self.database,
            market_provider=FakeMarketProvider(selector_bars()),
            universe_provider=FakeUniverseProvider(),
        )

    def tearDown(self) -> None:
        self.engine.close()
        self.email_gateway.close()
        self.market_gateway.close()
        self.events.stop()
        self.temp.cleanup()

    def test_bootstrap_weekly_once_and_failure_preserve_last_candidates(self) -> None:
        snapshot = self.engine.bootstrap(date(2026, 1, 1))
        self.assertTrue(self.store.is_bootstrapped())
        self.assertEqual(len(snapshot.selected), 1)
        old_candidates = self.store.load_candidates()

        weekly = self.engine.weekly_once(date(2026, 1, 4))
        self.assertIsNotNone(weekly)
        self.assertIsNone(self.engine.weekly_once(date(2026, 1, 4)))

        self.engine.universe_provider = FailingUniverseProvider()
        with self.assertRaises(RuntimeError):
            self.engine.weekly_once(date(2026, 1, 11))
        self.assertEqual(self.store.load_candidates(), old_candidates)

    def test_missed_weekly_run_is_scheduled_off_event_thread_once(self) -> None:
        self.store.set_metadata("bootstrap_complete", "1")
        blocking = BlockingUniverseProvider()
        self.engine.universe_provider = blocking
        started = monotonic()
        future = self.engine.schedule_missed_weekly(
            datetime(2026, 1, 5, 9, 0, tzinfo=CHINA_TZ)
        )
        elapsed = monotonic() - started
        self.assertIsNotNone(future)
        self.assertLess(elapsed, 0.1)
        self.assertTrue(blocking.started.wait(1))
        blocking.release.set()
        assert future is not None
        self.assertIsNotNone(future.result(2))
        self.assertIsNone(
            self.engine.schedule_missed_weekly(
                datetime(2026, 1, 5, 9, 1, tzinfo=CHINA_TZ)
            )
        )

    def test_failed_scheduled_weekly_waits_for_restart_before_retry(self) -> None:
        self.store.set_metadata("bootstrap_complete", "1")
        self.engine.universe_provider = FailingUniverseProvider()
        now = datetime(2026, 1, 5, 9, 0, tzinfo=CHINA_TZ)

        future = self.engine.schedule_missed_weekly(now)
        assert future is not None
        with self.assertRaises(RuntimeError):
            future.result(2)
        self.assertIsNone(
            self.engine.schedule_missed_weekly(now + timedelta(minutes=1))
        )

    def test_store_prevents_concurrent_duplicate_job_start(self) -> None:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(
                pool.map(
                    lambda _: self.store.start_job("weekly", "2026-01-04"),
                    range(8),
                )
            )
        self.assertEqual(results.count(True), 1)

    def test_end_to_end_tick_email_result_switches_long_and_flat(self) -> None:
        FakeSmtp.messages = []
        self.engine.market_provider = FakeMarketProvider(turtle_bars())
        self.database.save_bar_data(turtle_bars())
        self.store.set_metadata("bootstrap_complete", "1")
        self.store.save_selection(
            SelectionSnapshot(
                selector_name="rule_based",
                as_of=date(2026, 1, 1),
                before_trend_filter=(
                    CandidateData("000001", Exchange.SZSE, "A", "test"),
                ),
                selected=(CandidateData("000001", Exchange.SZSE, "A", "test"),),
                excluded_by_active_trend=(),
                created_at=datetime.now(CHINA_TZ),
            )
        )
        self.engine.initialize(connect_gateways=False)
        self.email_gateway.connect(
            {
                "orders_dir": str(self.root / "orders"),
                "smtp_server": "smtp.test",
                "smtp_sender": "from@test",
                "smtp_receiver": "to@test",
            }
        )

        buy_tick = TickData(
            "ASHARE_MD",
            "000001",
            Exchange.SZSE,
            datetime(2026, 1, 2, 10, 0, tzinfo=CHINA_TZ),
            last_price=10.5,
        )
        self.assertEqual(len(self.engine.scan_tick(buy_tick)), 1)
        self.email_gateway.wait_for_idle(2)
        for _ in range(100):
            position = self.store.get_position("turtle", "000001", Exchange.SZSE)
            if position.is_long:
                break
            sleep(0.01)
        self.assertTrue(position.is_long)
        self.assertEqual(position.shares, 500)
        self.assertEqual(position.selector_name, "rule_based")
        self.assertAlmostEqual(position.stop_loss or 0, 8.5)

        self.store.save_selection(
            SelectionSnapshot(
                selector_name="rule_based",
                as_of=date(2026, 1, 4),
                before_trend_filter=(),
                selected=(),
                excluded_by_active_trend=(),
                created_at=datetime.now(CHINA_TZ),
            )
        )
        self.engine.refresh_subscriptions()
        self.assertIn("000001.SZSE", self.market_gateway.subscriptions)

        sell_tick = TickData(
            "ASHARE_MD",
            "000001",
            Exchange.SZSE,
            datetime(2026, 1, 2, 10, 1, tzinfo=CHINA_TZ),
            last_price=8.5,
        )
        self.assertEqual(len(self.engine.scan_tick(sell_tick)), 1)
        self.email_gateway.wait_for_idle(2)
        for _ in range(100):
            position = self.store.get_position("turtle", "000001", Exchange.SZSE)
            if not position.is_long:
                break
            sleep(0.01)
        self.assertFalse(position.is_long)
        self.assertEqual(position.shares, 0)
        self.assertEqual(len(FakeSmtp.messages), 2)
        for _ in range(100):
            if not self.market_gateway.subscriptions:
                break
            sleep(0.01)
        self.assertEqual(self.market_gateway.subscriptions, {})

    def test_scan_once_evaluates_fetched_ticks_without_starting_service(self) -> None:
        self.engine.market_provider = FakeMarketProvider(turtle_bars())
        self.database.save_bar_data(turtle_bars())
        self.store.set_metadata("bootstrap_complete", "1")
        self.store.save_selection(
            SelectionSnapshot(
                selector_name="rule_based",
                as_of=date(2026, 1, 1),
                before_trend_filter=(
                    CandidateData("000001", Exchange.SZSE, "A", "test"),
                ),
                selected=(CandidateData("000001", Exchange.SZSE, "A", "test"),),
                excluded_by_active_trend=(),
                created_at=datetime.now(CHINA_TZ),
            )
        )

        self.engine.initialize(dry_run=True)
        self.engine.scan_once(timeout=2)

        paths = list((self.root / "orders").glob("*.csv"))
        self.assertEqual(len(paths), 1)
        with paths[0].open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([row["status"] for row in rows], ["DRY_RUN"])
        position = self.store.get_position("turtle", "000001", Exchange.SZSE)
        self.assertFalse(position.is_long)

    def test_scan_once_applies_new_alert_state_before_returning(self) -> None:
        self.engine.market_provider = FakeMarketProvider(turtle_bars())
        self.database.save_bar_data(turtle_bars())
        self.store.set_metadata("bootstrap_complete", "1")
        self.store.save_selection(
            SelectionSnapshot(
                selector_name="rule_based",
                as_of=date(2026, 1, 1),
                before_trend_filter=(
                    CandidateData("000001", Exchange.SZSE, "A", "test"),
                ),
                selected=(CandidateData("000001", Exchange.SZSE, "A", "test"),),
                excluded_by_active_trend=(),
                created_at=datetime.now(CHINA_TZ),
            )
        )

        self.engine.scan_once(timeout=2)

        position = self.store.get_position("turtle", "000001", Exchange.SZSE)
        self.assertTrue(position.is_long)
        self.assertEqual(len(FakeSmtp.messages), 1)


class ConfigMigrationTests(unittest.TestCase):
    def test_migrates_only_configuration_into_vnpy_files(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "out"
            root.joinpath("config.example.json").write_text(
                json.dumps(
                    {
                        "market_data": {"provider": "csv", "daily_csv_path": "old.csv"},
                        "email": {"smtp_host": "smtp.default"},
                    }
                ),
                encoding="utf-8",
            )
            root.joinpath("config.json").write_text(
                json.dumps(
                    {
                        "service": {
                            "intraday": {
                                "quote_provider": "akshare",
                                "interval_seconds": 30,
                            }
                        },
                        "selector": {
                            "active_profile": "rule_based_ma_guard",
                            "profiles": {
                                "rule_based_ma_guard": {
                                    "type": "rule_based_ma_guard",
                                    "config": {"min_market_cap": 30_000_000_000},
                                }
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            root.joinpath(".env").write_text(
                "SMTP_HOST=smtp.test\nSMTP_PORT=465\nSMTP_SENDER=from@test\n"
                "SMTP_RECIPIENTS=a@test,b@test\n",
                encoding="utf-8",
            )
            root.joinpath("portfolio.json").write_text("{}", encoding="utf-8")
            vt_path, app_path = migrate_legacy_config(root, output)
            vt = json.loads(vt_path.read_text(encoding="utf-8"))
            app = json.loads(app_path.read_text(encoding="utf-8"))
            self.assertEqual(vt["datafeed.name"], "ashare")
            self.assertEqual(vt["database.name"], "sqlite")
            self.assertEqual(vt["email.server"], "smtp.test")
            self.assertEqual(app["service"]["quote_interval_seconds"], 30)
            self.assertEqual(
                app["selection"]["class_name"], "MovingAverageGuardTurtleSelector"
            )
            self.assertFalse(output.joinpath("portfolio.json").exists())

    def test_migrates_csv_selector_profile_semantics(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            root.joinpath("config.example.json").write_text(
                json.dumps(
                    {
                        "selector": {
                            "active_profile": "candidate_pool",
                            "profiles": {
                                "candidate_pool": {
                                    "type": "csv",
                                    "config": {"csv_path": "inputs/watchlist.csv"},
                                }
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )
            _, app_path = migrate_legacy_config(root, root / "out")
            app = json.loads(app_path.read_text(encoding="utf-8"))
            self.assertEqual(app["selection"]["class_name"], "CsvSelector")
            self.assertEqual(app["selection"]["selector_name"], "candidate_pool")
            self.assertEqual(app["selection"]["csv_path"], "inputs/watchlist.csv")

    def test_flat_local_selector_values_override_example_profiles(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            root.joinpath("config.example.json").write_text(
                json.dumps(
                    {
                        "selector": {
                            "active_profile": "rule_based",
                            "profiles": {
                                "rule_based": {
                                    "type": "rule_based",
                                    "config": {
                                        "min_market_cap": 20_000_000_000,
                                        "universe_csv_path": "example.csv",
                                    },
                                }
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )
            root.joinpath("config.json").write_text(
                json.dumps(
                    {
                        "selector": {
                            "provider": "rule_based_ma_guard",
                            "min_market_cap": 30_000_000_000,
                            "universe_csv_path": "local.csv",
                        },
                        "service": {
                            "weekly_selection": {
                                "output_dir": "reports",
                                "bar_workers": 3,
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            _, app_path = migrate_legacy_config(root, root / "out")
            app = json.loads(app_path.read_text(encoding="utf-8"))

            self.assertEqual(
                app["selection"]["class_name"],
                "MovingAverageGuardTurtleSelector",
            )
            self.assertEqual(app["selection"]["selector_name"], "rule_based_ma_guard")
            self.assertEqual(app["selection"]["min_market_cap"], 30_000_000_000)
            self.assertEqual(app["universe"]["csv_path"], "local.csv")
            self.assertEqual(app["selection"]["output_dir"], "reports")
            self.assertEqual(app["service"]["bootstrap_workers"], 3)


if __name__ == "__main__":
    unittest.main()
