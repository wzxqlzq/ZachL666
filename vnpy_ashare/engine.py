"""Headless vn.py application engine for weekly selection and turtle alerts."""

from concurrent.futures import Future, ThreadPoolExecutor, as_completed
import csv
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from threading import Event as ThreadEvent, Lock
from typing import Any

from vnpy.event import EVENT_TIMER, Event, EventEngine
from vnpy.trader.constant import Interval, OrderType
from vnpy.trader.database import BaseDatabase, get_database
from vnpy.trader.engine import BaseEngine, MainEngine
from vnpy.trader.event import EVENT_TICK
from vnpy.trader.object import BarData, SubscribeRequest, TickData
from vnpy.trader.utility import TEMP_DIR

from .base import (
    APP_NAME,
    EMAIL_GATEWAY_NAME,
    EVENT_ASHARE_ALERT,
    EVENT_ASHARE_SELECTION,
    EVENT_ASHARE_SIGNAL,
    MARKET_GATEWAY_NAME,
    AlertOrderRequest,
    AlertResultData,
    AlertStatus,
    SelectionContext,
    SelectionSnapshot,
    UniverseData,
)
from .config import load_app_settings
from .factors import (
    InactiveTurtleTrendFactor,
    MovingAverageGuardFactor,
    PriceVolumeSetupFactor,
    StaticUniverseFactor,
)
from .gateway import AshareMarketGateway, EmailAlertGateway
from .provider import (
    MarketDataProvider,
    UniverseProvider,
    build_market_provider,
    build_universe_provider,
)
from .selection import BUILTIN_SELECTORS
from .store import AshareStateStore
from .strategy import BUILTIN_STRATEGIES
from .template import (
    FactorTemplate,
    SelectorTemplate,
    SignalStrategyTemplate,
    discover_classes,
)
from .utility import CHINA_TZ, latest_scheduled_date


class AshareTurtleEngine(BaseEngine):
    """Coordinates data synchronization, selection, signals and alert results."""

    engine_name = APP_NAME
    weekly_job_name = "weekly_selection"

    def __init__(
        self,
        main_engine: MainEngine,
        event_engine: EventEngine,
        engine_name: str = APP_NAME,
        *,
        settings: dict[str, Any] | None = None,
        store: AshareStateStore | None = None,
        database: BaseDatabase | None = None,
        market_provider: MarketDataProvider | None = None,
        universe_provider: UniverseProvider | None = None,
    ) -> None:
        super().__init__(main_engine, event_engine, engine_name)
        self.settings = settings or load_app_settings()
        self.store = store or AshareStateStore(TEMP_DIR.joinpath("ashare_turtle.db"))
        self.database = database
        self.market_provider = market_provider
        self.universe_provider = universe_provider
        self.selector: SelectorTemplate
        self.strategy: SignalStrategyTemplate
        self.factor_classes: dict[str, type[FactorTemplate]] = {}
        self.selector_classes: dict[str, type[SelectorTemplate]] = {}
        self.strategy_classes: dict[str, type[SignalStrategyTemplate]] = {}
        self.worker = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="ashare-engine"
        )
        self.weekly_future: Future[SelectionSnapshot | None] | None = None
        self._weekly_attempt_key: str | None = None
        self.service_active = False
        self.initialized = False
        self._registered = False
        self._schedule_lock = Lock()
        self._bar_cache: dict[tuple[str, date], tuple[BarData, ...]] = {}
        self._load_extensions()

    def _load_extensions(self) -> None:
        builtin_factors = {
            item.__name__: item
            for item in (
                StaticUniverseFactor,
                PriceVolumeSetupFactor,
                MovingAverageGuardFactor,
                InactiveTurtleTrendFactor,
            )
        }
        self.factor_classes = {
            **builtin_factors,
            **discover_classes(
                TEMP_DIR.joinpath("ashare_factors"),
                FactorTemplate,  # type: ignore[type-abstract]
            ),
        }
        self.selector_classes = {
            **BUILTIN_SELECTORS,
            **discover_classes(
                TEMP_DIR.joinpath("ashare_selectors"),
                SelectorTemplate,  # type: ignore[type-abstract]
            ),
        }
        self.strategy_classes = {
            **BUILTIN_STRATEGIES,
            **discover_classes(
                TEMP_DIR.joinpath("ashare_strategies"),
                SignalStrategyTemplate,  # type: ignore[type-abstract]
            ),
        }

        selection_setting = self.settings["selection"]
        selector_name = str(selection_setting["class_name"])
        try:
            self.selector = self.selector_classes[selector_name](selection_setting)
        except KeyError as exc:
            raise ValueError(f"Unknown selector class: {selector_name}") from exc
        self._apply_factor_configuration(selection_setting)

        strategy_setting = self.settings["strategy"]
        strategy_name = str(strategy_setting["class_name"])
        try:
            self.strategy = self.strategy_classes[strategy_name](strategy_setting)
        except KeyError as exc:
            raise ValueError(f"Unknown strategy class: {strategy_name}") from exc

    def _apply_factor_configuration(self, setting: dict[str, Any]) -> None:
        for setting_key, attribute in (
            ("preselection_factors", "preselection_factors"),
            ("final_factors", "final_factors"),
        ):
            definitions = setting.get(setting_key)
            if definitions is None:
                continue
            factors: list[FactorTemplate] = []
            for definition in definitions:
                class_name = str(definition["class_name"])
                try:
                    factor_class = self.factor_classes[class_name]
                except KeyError as exc:
                    raise ValueError(f"Unknown factor class: {class_name}") from exc
                factors.append(factor_class(definition.get("parameters", {})))
            if not hasattr(self.selector, attribute):
                raise ValueError(
                    f"Selector {type(self.selector).__name__} does not expose {attribute}"
                )
            setattr(self.selector, attribute, factors)

    def initialize(
        self, dry_run: bool | None = None, connect_gateways: bool = True
    ) -> None:
        if not self.initialized:
            if self.database is None:
                self.database = get_database()
            if self.market_provider is None:
                self.market_provider = build_market_provider(self.settings)
            if self.universe_provider is None:
                self.universe_provider = build_universe_provider(self.settings)
            self._register_events()
            self.initialized = True

        market_gateway = self.main_engine.get_gateway(MARKET_GATEWAY_NAME)
        email_gateway = self.main_engine.get_gateway(EMAIL_GATEWAY_NAME)
        if isinstance(market_gateway, AshareMarketGateway):
            market_gateway.provider = self.market_provider
            market_gateway.store = self.store
        if isinstance(email_gateway, EmailAlertGateway):
            email_gateway.store = self.store

        if connect_gateways:
            if isinstance(market_gateway, AshareMarketGateway):
                market_gateway.connect(self._market_gateway_setting())
            if isinstance(email_gateway, EmailAlertGateway):
                email_setting = dict(self.settings["email_gateway"])
                if dry_run is not None:
                    email_setting["dry_run"] = dry_run
                email_gateway.connect(email_setting)
        if dry_run is not None:
            self._set_dry_run(dry_run)

    def _market_gateway_setting(self) -> dict[str, Any]:
        service = self.settings["service"]
        return {
            "quote_interval_seconds": service["quote_interval_seconds"],
            "sessions": service["sessions"],
        }

    def _set_dry_run(self, dry_run: bool) -> None:
        gateway = self.main_engine.get_gateway(EMAIL_GATEWAY_NAME)
        if isinstance(gateway, EmailAlertGateway):
            gateway.dry_run = dry_run

    def _register_events(self) -> None:
        if self._registered:
            return
        self.event_engine.register(EVENT_TIMER, self.process_timer_event)
        self.event_engine.register(EVENT_TICK, self.process_tick_event)
        self.event_engine.register(EVENT_ASHARE_ALERT, self.process_alert_event)
        self._registered = True

    def start_service(self, dry_run: bool | None = None) -> None:
        self.initialize(dry_run=dry_run)
        if not self.store.is_bootstrapped():
            raise RuntimeError(
                "Bootstrap has not completed; run `ashare-turtle bootstrap` first"
            )
        self.service_active = True
        self.refresh_subscriptions()
        self.schedule_missed_weekly(datetime.now(CHINA_TZ))
        self.write_log("A-share turtle headless service started")

    def process_timer_event(self, event: Event) -> None:
        del event
        if self.service_active:
            self.schedule_missed_weekly(datetime.now(CHINA_TZ))

    def schedule_missed_weekly(
        self, now: datetime
    ) -> Future[SelectionSnapshot | None] | None:
        selection = self.settings["selection"]
        schedule_date = latest_scheduled_date(
            now,
            int(selection["weekday"]),
            time.fromisoformat(str(selection["time"])),
        )
        key = schedule_date.isoformat()
        if self.store.job_succeeded(self.weekly_job_name, key):
            return None
        with self._schedule_lock:
            if self.weekly_future and not self.weekly_future.done():
                return self.weekly_future
            # Preserve the legacy once-per-process retry policy.  A failed run
            # keeps the old candidates and is retried after a service restart.
            if self._weekly_attempt_key == key:
                return None
            self._weekly_attempt_key = key
            self.weekly_future = self.worker.submit(self.weekly_once, schedule_date)
            return self.weekly_future

    def bootstrap(self, as_of: date | None = None) -> SelectionSnapshot:
        self.initialize(connect_gateways=False)
        target = as_of or datetime.now(CHINA_TZ).date()
        schedule_key = target.isoformat()
        if not self.store.start_job("bootstrap", schedule_key):
            raise RuntimeError(
                f"Bootstrap already running or succeeded for {schedule_key}"
            )
        try:
            snapshot, populated = self._sync_and_select(target, full_history=True)
            minimum = int(self.settings["service"].get("database_ready_min_symbols", 1))
            if populated < minimum:
                raise RuntimeError(
                    f"Only {populated} symbols have daily bars, require at least {minimum}"
                )
            self.store.set_metadata("bootstrap_complete", "1")
            self.store.set_metadata("bootstrap_date", target.isoformat())
            self.store.finish_job("bootstrap", schedule_key, True)
            self.refresh_subscriptions()
            return snapshot
        except Exception as exc:
            self.store.finish_job("bootstrap", schedule_key, False, str(exc))
            raise

    def weekly_once(self, as_of: date | None = None) -> SelectionSnapshot | None:
        self.initialize(connect_gateways=False)
        target = as_of or datetime.now(CHINA_TZ).date()
        key = target.isoformat()
        if not self.store.start_job(self.weekly_job_name, key):
            return None
        try:
            snapshot, _ = self._sync_and_select(target, full_history=False)
            self.store.finish_job(self.weekly_job_name, key, True)
            self.refresh_subscriptions()
            return snapshot
        except Exception as exc:
            self.store.finish_job(self.weekly_job_name, key, False, str(exc))
            self.write_log(f"Weekly selection failed for {key}: {exc}")
            raise

    def _sync_and_select(
        self,
        as_of: date,
        *,
        full_history: bool,
    ) -> tuple[SelectionSnapshot, int]:
        assert self.database is not None
        assert self.universe_provider is not None
        records = self.universe_provider.load_universe()
        if not records:
            raise RuntimeError("Stock universe provider returned no records")
        records = self._refresh_market_caps(records)
        populated, latest_dates = self._sync_history(records, as_of, full_history)
        records = self._apply_listing_status(records, latest_dates)
        bars_by_symbol = {
            item.vt_symbol: self._load_bars(item, as_of) for item in records
        }
        snapshot = self.selector.select(
            as_of,
            SelectionContext(universe=tuple(records), bars_by_symbol=bars_by_symbol),
        )
        # Candidate replacement is the transaction boundary.  A preceding failure
        # therefore leaves the prior successful pool untouched.
        self.store.save_universe(records)
        self.store.save_selection(snapshot)
        output_path = self._write_selection_csv(snapshot)
        self._bar_cache.clear()
        self.event_engine.put(Event(EVENT_ASHARE_SELECTION, snapshot))
        if self.settings["selection"].get("notify"):
            self._send_selection_notification(snapshot, output_path)
        return snapshot, populated

    def _refresh_market_caps(self, records: list[UniverseData]) -> list[UniverseData]:
        assert self.universe_provider is not None
        loader = getattr(self.universe_provider, "load_market_caps", None)
        if loader is None:
            return records
        page_size = max(1, int(self.settings["universe"].get("page_size", 100)))
        updates: dict[str, UniverseData] = {}
        for index in range(0, len(records), page_size):
            for item in loader(records[index : index + page_size]):
                if item.market_cap > 0:
                    updates[item.vt_symbol] = item
        return [updates.get(item.vt_symbol, item) for item in records]

    def _sync_history(
        self,
        records: list[UniverseData],
        as_of: date,
        full_history: bool,
    ) -> tuple[int, dict[str, date]]:
        assert self.database is not None
        assert self.market_provider is not None
        market_provider = self.market_provider
        lookback = int(self.settings["market_data"].get("lookback_days", 500))
        default_start = as_of - timedelta(days=lookback)
        overview = {
            (item.symbol, item.exchange): item.end.date()
            for item in self.database.get_bar_overview()
            if item.exchange and item.interval == Interval.DAILY and item.end
        }

        def fetch(record: UniverseData) -> tuple[UniverseData, list[BarData]]:
            latest = overview.get((record.symbol, record.exchange))
            start = (
                default_start
                if full_history or latest is None
                else latest + timedelta(days=1)
            )
            if start > as_of:
                return record, []
            bars = market_provider.load_bars(
                record.symbol, record.exchange, start, as_of
            )
            return record, bars

        workers = max(1, int(self.settings["service"].get("bootstrap_workers", 6)))
        fetched: dict[str, list[BarData]] = {}
        failures: list[str] = []
        with ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="ashare-history"
        ) as pool:
            futures = {pool.submit(fetch, item): item for item in records}
            for future in as_completed(futures):
                record = futures[future]
                try:
                    _, bars = future.result()
                    fetched[record.vt_symbol] = bars
                except Exception as exc:
                    failures.append(f"{record.vt_symbol}: {exc}")

        for bars in fetched.values():
            if bars:
                vt_symbol = bars[0].vt_symbol
                if not self.database.save_bar_data(bars):
                    raise RuntimeError(f"Failed to save bars for {vt_symbol}")
        populated = 0
        for item in records:
            if fetched.get(item.vt_symbol) or overview.get(
                (item.symbol, item.exchange)
            ):
                populated += 1
        if populated == 0:
            detail = failures[0] if failures else "providers returned no daily bars"
            raise RuntimeError(f"No A-share history could be synchronized: {detail}")
        if failures:
            self.write_log(
                f"History sync completed with {len(failures)} provider errors; existing bars were retained"
            )
        current_symbols = {item.vt_symbol for item in records}
        refreshed_overview = {
            f"{item.symbol}.{item.exchange.value}": item.end.date()
            for item in self.database.get_bar_overview()
            if item.exchange
            and item.interval == Interval.DAILY
            and item.end
            and f"{item.symbol}.{item.exchange.value}" in current_symbols
            and item.end.date() <= as_of
        }
        return populated, refreshed_overview

    def _apply_listing_status(
        self,
        records: list[UniverseData],
        latest_dates: dict[str, date],
    ) -> list[UniverseData]:
        """Exclude stale listings and label the legacy suspension pattern."""

        if not latest_dates:
            return records
        market_date = max(latest_dates.values())
        detector = getattr(self.market_provider, "suspended_reason", None)
        result: list[UniverseData] = []
        for record in records:
            if record.status.strip():
                result.append(record)
                continue
            latest = latest_dates.get(record.vt_symbol)
            if latest == market_date:
                result.append(record)
                continue
            status = "exclude"
            if latest is not None and detector is not None:
                try:
                    if detector(record.symbol, record.exchange, market_date):
                        status = "suspended"
                except Exception:
                    pass
            result.append(replace(record, status=status))
        return result

    def _load_bars(self, record: UniverseData, as_of: date) -> list[BarData]:
        assert self.database is not None
        lookback = int(self.settings["market_data"].get("lookback_days", 500))
        return self.database.load_bar_data(
            record.symbol,
            record.exchange,
            Interval.DAILY,
            datetime.combine(as_of - timedelta(days=lookback), time.min, CHINA_TZ),
            datetime.combine(as_of, time.max, CHINA_TZ),
        )

    def _write_selection_csv(self, snapshot: SelectionSnapshot) -> Path:
        raw_dir = Path(
            str(self.settings["selection"].get("output_dir", "selection_outputs"))
        )
        output_dir = raw_dir if raw_dir.is_absolute() else TEMP_DIR.joinpath(raw_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir.joinpath(
            f"{snapshot.selector_name}_{snapshot.as_of.isoformat()}.csv"
        )
        excluded = {item.vt_symbol for item in snapshot.excluded_by_active_trend}
        selected = {item.vt_symbol for item in snapshot.selected}
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=[
                    "selector_name",
                    "as_of",
                    "vt_symbol",
                    "name",
                    "reason",
                    "stage",
                ],
            )
            writer.writeheader()
            for item in snapshot.before_trend_filter:
                stage = (
                    "selected"
                    if item.vt_symbol in selected
                    else "active_trend_excluded"
                )
                if item.vt_symbol not in excluded and item.vt_symbol not in selected:
                    stage = "preselected"
                writer.writerow(
                    {
                        "selector_name": snapshot.selector_name,
                        "as_of": snapshot.as_of.isoformat(),
                        "vt_symbol": item.vt_symbol,
                        "name": item.name,
                        "reason": item.reason,
                        "stage": stage,
                    }
                )
        return path

    def _send_selection_notification(
        self,
        snapshot: SelectionSnapshot,
        output_path: Path,
    ) -> None:
        selected = (
            "\n".join(f"- {item.vt_symbol} {item.name}" for item in snapshot.selected)
            or "(无)"
        )
        subject = (
            f"[选股报告] {snapshot.as_of.isoformat()} "
            f"初筛={len(snapshot.before_trend_filter)} 入选={len(snapshot.selected)}"
        )
        content = (
            f"目标日期: {snapshot.as_of.isoformat()}\n输出文件: {output_path}\n\n"
            f"趋势过滤后入选:\n{selected}"
        )
        self.main_engine.send_notification(content, subject)

    def refresh_subscriptions(self) -> None:
        requests_by_symbol = {
            item.vt_symbol: SubscribeRequest(symbol=item.symbol, exchange=item.exchange)
            for item in self.store.load_candidates()
        }
        for position in self.store.load_long_positions(self.strategy.strategy_name):
            requests_by_symbol[position.vt_symbol] = SubscribeRequest(
                symbol=position.symbol, exchange=position.exchange
            )
        requests = list(requests_by_symbol.values())
        gateway = self.main_engine.get_gateway(MARKET_GATEWAY_NAME)
        if isinstance(gateway, AshareMarketGateway):
            gateway.replace_subscriptions(requests)
            gateway.refresh_contracts()

    def process_tick_event(self, event: Event) -> None:
        if not self.service_active:
            return
        tick = event.data
        if not isinstance(tick, TickData) or tick.gateway_name != MARKET_GATEWAY_NAME:
            return
        tracked = {item.vt_symbol for item in self.store.load_candidates()}
        tracked.update(
            item.vt_symbol
            for item in self.store.load_long_positions(self.strategy.strategy_name)
        )
        if tick.vt_symbol not in tracked:
            return
        self.scan_tick(tick)

    def scan_tick(self, tick: TickData) -> list[str]:
        """Evaluate one tick and return submitted vn.py order identifiers."""

        if not self.store.is_bootstrapped():
            raise RuntimeError("Bootstrap has not completed")
        assert self.database is not None
        cache_key = (tick.vt_symbol, tick.datetime.date())
        completed = self._bar_cache.get(cache_key)
        if completed is None:
            lookback = int(self.settings["market_data"].get("lookback_days", 500))
            bars = self.database.load_bar_data(
                tick.symbol,
                tick.exchange,
                Interval.DAILY,
                tick.datetime - timedelta(days=lookback),
                tick.datetime - timedelta(microseconds=1),
            )
            completed = tuple(
                bar for bar in bars if bar.datetime.date() < tick.datetime.date()
            )
            self._bar_cache[cache_key] = completed
        position = self.store.get_position(
            self.strategy.strategy_name, tick.symbol, tick.exchange
        )
        signals = self.strategy.on_tick(tick, list(completed), position)
        orderids: list[str] = []
        for raw_signal in signals:
            signal = replace(raw_signal, selector_name=self.selector.selector_name)
            self.event_engine.put(Event(EVENT_ASHARE_SIGNAL, signal))
            volume = signal.suggested_volume
            if volume is None:
                volume = position.shares
            request = AlertOrderRequest(
                symbol=signal.symbol,
                exchange=signal.exchange,
                direction=signal.direction,
                type=OrderType.LIMIT,
                volume=volume,
                price=signal.price,
                offset=signal.offset,
                reference=f"{APP_NAME}:{signal.strategy_name}",
                signal_key=signal.key,
                selector_name=signal.selector_name or self.selector.selector_name,
                strategy_name=signal.strategy_name,
                signal_datetime=signal.datetime,
                reason=signal.reason,
                risk_note=signal.risk_note,
                suggested_notional=signal.suggested_notional,
                atr=signal.atr,
                stop_loss=signal.stop_loss,
                risk_amount=signal.risk_amount,
            )
            orderid = self.main_engine.send_order(request, EMAIL_GATEWAY_NAME)
            if orderid:
                orderids.append(orderid)
        return orderids

    def process_alert_event(self, event: Event) -> None:
        result = event.data
        if not isinstance(result, AlertResultData):
            return
        if result.status == AlertStatus.NEW:
            self.store.apply_alert_result(result)
            self.refresh_subscriptions()
        elif result.status in {AlertStatus.FAILED, AlertStatus.DRY_RUN}:
            release = getattr(self.strategy, "release_signal", None)
            if release:
                release(result.signal_key)

    def scan_once(self, timeout: float = 60) -> None:
        self.initialize()
        if not self.store.is_bootstrapped():
            raise RuntimeError("Bootstrap has not completed")
        self.refresh_subscriptions()
        gateway = self.main_engine.get_gateway(MARKET_GATEWAY_NAME)
        if not isinstance(gateway, AshareMarketGateway):
            raise RuntimeError("AshareMarketGateway is not registered")
        future = gateway.poll_now(datetime.now(CHINA_TZ))
        if future:
            # The service event handler is intentionally inactive for a one-shot
            # command, so evaluate the asynchronously fetched ticks here.
            for tick in future.result(timeout=timeout):
                self.scan_tick(tick)
        email = self.main_engine.get_gateway(EMAIL_GATEWAY_NAME)
        if isinstance(email, EmailAlertGateway):
            if not email.wait_for_idle(timeout):
                raise TimeoutError("Timed out waiting for email alerts")
            # Email results are applied by the event handler.  A FIFO barrier
            # ensures one-shot commands do not exit before LONG/FLAT is durable.
            barrier_type = f"eAshareScanBarrier{id(self)}"
            drained = ThreadEvent()

            def mark_drained(event: Event) -> None:
                del event
                drained.set()

            self.event_engine.register(barrier_type, mark_drained)
            try:
                self.event_engine.put(Event(barrier_type))
                if not drained.wait(timeout):
                    raise TimeoutError("Timed out applying email alert results")
            finally:
                self.event_engine.unregister(barrier_type, mark_drained)

    def write_log(self, message: str) -> None:
        self.main_engine.write_log(message, APP_NAME)

    def close(self) -> None:
        self.service_active = False
        if self._registered:
            self.event_engine.unregister(EVENT_TIMER, self.process_timer_event)
            self.event_engine.unregister(EVENT_TICK, self.process_tick_event)
            self.event_engine.unregister(EVENT_ASHARE_ALERT, self.process_alert_event)
            self._registered = False
        self.worker.shutdown(wait=True, cancel_futures=False)
