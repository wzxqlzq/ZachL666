"""Polling A-share market-data gateway."""

from concurrent.futures import Future, ThreadPoolExecutor
from copy import copy
from datetime import datetime
from threading import Lock
from time import monotonic
from typing import Any

from vnpy.event import EVENT_TIMER, Event, EventEngine
from vnpy.trader.constant import Exchange, Product, Status
from vnpy.trader.gateway import BaseGateway
from vnpy.trader.object import (
    CancelRequest,
    ContractData,
    HistoryRequest,
    OrderRequest,
    SubscribeRequest,
    TickData,
)
from vnpy.trader.utility import TEMP_DIR

from ..base import MARKET_GATEWAY_NAME
from ..config import load_app_settings
from ..datafeed import AshareDatafeed
from ..provider import MarketDataProvider, build_market_provider
from ..store import AshareStateStore
from ..utility import CHINA_TZ, in_sessions, parse_sessions


class AshareMarketGateway(BaseGateway):
    """Expose provider quotes and daily history through standard vn.py APIs."""

    default_name = MARKET_GATEWAY_NAME
    default_setting = {
        "quote_interval_seconds": 60,
        "sessions": "09:30-11:30,13:00-15:00",
        "state_database": "ashare_turtle.db",
    }
    exchanges = [Exchange.SSE, Exchange.SZSE, Exchange.BSE]

    def __init__(
        self,
        event_engine: EventEngine,
        gateway_name: str,
        provider: MarketDataProvider | None = None,
        store: AshareStateStore | None = None,
    ) -> None:
        super().__init__(event_engine, gateway_name)
        self.provider = provider
        self.datafeed: AshareDatafeed | None = None
        self.store = store
        self.subscriptions: dict[str, SubscribeRequest] = {}
        self.quote_interval = 60.0
        self.sessions = parse_sessions(["09:30-11:30", "13:00-15:00"])
        self.executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="ashare-quotes"
        )
        self.poll_future: Future[list[TickData]] | None = None
        self.last_poll = 0.0
        self.active = False
        self._lock = Lock()

    def connect(self, setting: dict[str, Any]) -> None:
        if self.active:
            return
        app_settings = load_app_settings()
        service = app_settings["service"]
        self.quote_interval = float(
            setting.get("quote_interval_seconds", service["quote_interval_seconds"])
        )
        raw_sessions = setting.get("sessions", service["sessions"])
        if isinstance(raw_sessions, str):
            raw_sessions = [
                part.strip() for part in raw_sessions.split(",") if part.strip()
            ]
        self.sessions = parse_sessions(raw_sessions)
        if self.provider is None:
            self.provider = build_market_provider(app_settings)
        self.datafeed = AshareDatafeed(self.provider)
        if self.store is None:
            state_database = str(setting.get("state_database", "ashare_turtle.db"))
            self.store = AshareStateStore(TEMP_DIR.joinpath(state_database))
        self.active = True
        self.refresh_contracts()
        self.event_engine.register(EVENT_TIMER, self.process_timer_event)
        self.write_log("A-share market gateway connected")

    def refresh_contracts(self) -> None:
        if self.store is None:
            return
        for record in self.store.load_universe():
            self.on_contract(
                ContractData(
                    symbol=record.symbol,
                    exchange=record.exchange,
                    name=record.name,
                    product=Product.EQUITY,
                    size=1,
                    pricetick=0.01,
                    min_volume=100,
                    history_data=True,
                    gateway_name=self.gateway_name,
                )
            )

    def subscribe(self, req: SubscribeRequest) -> None:
        with self._lock:
            self.subscriptions[req.vt_symbol] = req

    def replace_subscriptions(self, requests: list[SubscribeRequest]) -> None:
        """Atomically replace candidates while retaining caller-selected positions."""

        with self._lock:
            self.subscriptions = {req.vt_symbol: req for req in requests}

    def process_timer_event(self, event: Event) -> None:
        del event
        if not self.active or monotonic() - self.last_poll < self.quote_interval:
            return
        now = datetime.now(CHINA_TZ)
        if now.weekday() >= 5 or not in_sessions(now, self.sessions):
            return
        self.poll_now(now)

    def poll_now(self, at: datetime | None = None) -> Future[list[TickData]] | None:
        """Schedule a quote cycle; never wait on the event thread."""

        if not self.active or self.provider is None:
            return None
        with self._lock:
            if self.poll_future and not self.poll_future.done():
                return self.poll_future
            requests = list(self.subscriptions.values())
            self.last_poll = monotonic()
            self.poll_future = self.executor.submit(self._poll, requests, at)
            return self.poll_future

    def _poll(
        self, requests: list[SubscribeRequest], at: datetime | None
    ) -> list[TickData]:
        assert self.provider is not None
        ticks: list[TickData] = []
        for req in requests:
            if not self.active:
                break
            try:
                tick = self.provider.get_tick(req.symbol, req.exchange, at)
                tick.gateway_name = self.gateway_name
                self.on_tick(copy(tick))
                ticks.append(tick)
            except Exception as exc:
                self.write_log(f"Quote poll failed for {req.vt_symbol}: {exc}")
        return ticks

    def query_history(self, req: HistoryRequest) -> list:
        if self.datafeed is None:
            return []
        return self.datafeed.query_bar_history(req, self.write_log)

    def send_order(self, req: OrderRequest) -> str:
        order = req.create_order_data(
            f"REJECTED-{int(monotonic() * 1000)}", self.gateway_name
        )
        order.status = Status.REJECTED
        order.datetime = datetime.now(CHINA_TZ)
        self.on_order(order)
        self.write_log("Market-data gateway does not accept orders")
        return order.vt_orderid

    def cancel_order(self, req: CancelRequest) -> None:
        del req

    def query_account(self) -> None:
        return

    def query_position(self) -> None:
        return

    def close(self) -> None:
        if not self.active:
            return
        self.active = False
        self.event_engine.unregister(EVENT_TIMER, self.process_timer_event)
        self.executor.shutdown(wait=True, cancel_futures=True)
