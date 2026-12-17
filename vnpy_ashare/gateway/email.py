"""Email-only order adapter with durable idempotency and audit output."""

from concurrent.futures import Future, ThreadPoolExecutor, wait
from copy import copy
import csv
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
import smtplib
from threading import Lock
from typing import Any
from collections.abc import Callable

from vnpy.event import Event, EventEngine
from vnpy.trader.constant import Direction, Exchange, Offset, Status
from vnpy.trader.gateway import BaseGateway
from vnpy.trader.object import CancelRequest, OrderData, OrderRequest, SubscribeRequest
from vnpy.trader.setting import SETTINGS
from vnpy.trader.utility import TEMP_DIR

from ..base import (
    AlertOrderRequest,
    AlertResultData,
    AlertStatus,
    EMAIL_GATEWAY_NAME,
    EVENT_ASHARE_ALERT,
)
from ..config import load_app_settings
from ..store import AshareStateStore
from ..utility import CHINA_TZ


SmtpFactory = Callable[[str, int], Any]


class EmailAlertGateway(BaseGateway):
    """Convert order requests to audited email notifications, never trades."""

    default_name = EMAIL_GATEWAY_NAME
    default_setting = {
        "dry_run": False,
        "orders_dir": "orders",
        "state_database": "ashare_turtle.db",
    }
    exchanges = [Exchange.SSE, Exchange.SZSE, Exchange.BSE]

    fieldnames = [
        "datetime",
        "orderid",
        "signal_key",
        "selector_name",
        "strategy_name",
        "vt_symbol",
        "action",
        "price",
        "volume",
        "suggested_notional",
        "atr",
        "stop_loss",
        "risk_amount",
        "status",
        "reason",
        "risk_note",
        "error",
    ]

    def __init__(
        self,
        event_engine: EventEngine,
        gateway_name: str,
        store: AshareStateStore | None = None,
        smtp_factory: SmtpFactory | None = None,
    ) -> None:
        super().__init__(event_engine, gateway_name)
        self.store = store
        self.smtp_factory = smtp_factory or smtplib.SMTP_SSL
        self.executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="ashare-email"
        )
        self.futures: set[Future[None]] = set()
        self._lock = Lock()
        self.order_count = 0
        self.active = False
        self.dry_run = False
        self.orders_dir = TEMP_DIR.joinpath("orders")
        self.smtp_server = ""
        self.smtp_port = 465
        self.smtp_username = ""
        self.smtp_password = ""
        self.smtp_sender = ""
        self.smtp_receiver = ""

    def connect(self, setting: dict[str, Any]) -> None:
        if self.active:
            return
        config = load_app_settings()["email_gateway"]
        self.dry_run = self._as_bool(
            setting.get("dry_run", config.get("dry_run", False))
        )
        raw_orders = Path(
            str(setting.get("orders_dir", config.get("orders_dir", "orders")))
        )
        self.orders_dir = (
            raw_orders if raw_orders.is_absolute() else TEMP_DIR.joinpath(raw_orders)
        )
        self.orders_dir.mkdir(parents=True, exist_ok=True)
        if self.store is None:
            state_database = str(setting.get("state_database", "ashare_turtle.db"))
            self.store = AshareStateStore(TEMP_DIR.joinpath(state_database))
        self.smtp_server = str(setting.get("smtp_server", SETTINGS["email.server"]))
        self.smtp_port = int(setting.get("smtp_port", SETTINGS["email.port"]))
        self.smtp_username = str(
            setting.get("smtp_username", SETTINGS["email.username"])
        )
        self.smtp_password = str(
            setting.get("smtp_password", SETTINGS["email.password"])
        )
        self.smtp_sender = str(setting.get("smtp_sender", SETTINGS["email.sender"]))
        self.smtp_receiver = str(
            setting.get("smtp_receiver", SETTINGS["email.receiver"])
        )
        self.active = True
        self.write_log(f"Email alert gateway connected (dry_run={self.dry_run})")

    @staticmethod
    def _as_bool(value: object) -> bool:
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)

    def send_order(self, req: OrderRequest) -> str:
        with self._lock:
            self.order_count += 1
            orderid = (
                f"ALERT-{datetime.now(CHINA_TZ):%Y%m%d%H%M%S}-{self.order_count:06d}"
            )
        order = req.create_order_data(orderid, self.gateway_name)
        order.status = Status.SUBMITTING
        order.datetime = datetime.now(CHINA_TZ)
        self.on_order(copy(order))

        if not isinstance(req, AlertOrderRequest):
            order.status = Status.REJECTED
            self.on_order(copy(order))
            self.write_log("Email gateway requires AlertOrderRequest")
            return order.vt_orderid

        if not self._valid_semantics(req):
            order.status = Status.REJECTED
            self.on_order(copy(order))
            self.write_log(
                "Only BUY/open-long and SELL/close-short alerts are accepted"
            )
            return order.vt_orderid

        future = self.executor.submit(self._process, req, order)
        with self._lock:
            self.futures.add(future)
        future.add_done_callback(self._discard_future)
        return order.vt_orderid

    @staticmethod
    def _valid_semantics(req: AlertOrderRequest) -> bool:
        if not req.signal_key or not req.strategy_name:
            return False
        return (req.direction == Direction.LONG and req.offset == Offset.OPEN) or (
            req.direction == Direction.SHORT and req.offset == Offset.CLOSE
        )

    def _discard_future(self, future: Future[None]) -> None:
        with self._lock:
            self.futures.discard(future)

    def _process(self, req: AlertOrderRequest, order: OrderData) -> None:
        signal_time = req.signal_datetime or order.datetime or datetime.now(CHINA_TZ)
        action = "BUY" if req.offset == Offset.OPEN else "SELL"
        status = AlertStatus.FAILED
        error = ""
        assert self.store is not None
        try:
            if self.dry_run:
                status = AlertStatus.DRY_RUN
            elif not self.store.reserve_alert(req.signal_key, req, order.orderid):
                status = AlertStatus.DUPLICATE
            else:
                try:
                    self._send_email(req, action, signal_time)
                except Exception as exc:
                    error = str(exc)
                    self.store.finish_alert(
                        req.signal_key, AlertStatus.FAILED.value, error
                    )
                    raise
                self.store.finish_alert(req.signal_key, AlertStatus.NEW.value)
                status = AlertStatus.NEW
        except Exception as exc:
            error = error or str(exc)
            status = AlertStatus.FAILED

        result = AlertResultData(
            orderid=order.orderid,
            signal_key=req.signal_key,
            selector_name=req.selector_name,
            strategy_name=req.strategy_name,
            symbol=req.symbol,
            exchange=req.exchange,
            status=status,
            datetime=signal_time,
            action=action,
            price=req.price,
            volume=req.volume,
            reason=req.reason,
            risk_note=req.risk_note,
            stop_loss=req.stop_loss,
            error=error,
        )
        try:
            self._append_csv(req, result)
        except Exception as csv_exc:
            self.write_log(f"Order-intent CSV write failed: {csv_exc}")
            if status == AlertStatus.NEW:
                result = AlertResultData(**{**result.__dict__, "error": str(csv_exc)})

        order.status = (
            Status.REJECTED if status == AlertStatus.FAILED else Status.CANCELLED
        )
        self.on_order(copy(order))
        self.event_engine.put(Event(EVENT_ASHARE_ALERT, result))
        if status == AlertStatus.FAILED:
            self.write_log(f"Email alert failed for {req.signal_key}: {error}")

    def _send_email(
        self,
        req: AlertOrderRequest,
        action: str,
        signal_time: datetime,
    ) -> None:
        if not self.smtp_server or not self.smtp_sender or not self.smtp_receiver:
            raise ValueError("SMTP server, sender and receiver must be configured")
        message = EmailMessage()
        message["Subject"] = (
            f"[交易提醒] {action} {req.symbol}.{req.exchange.value} {signal_time.date()}"
        )
        message["From"] = self.smtp_sender
        message["To"] = self.smtp_receiver
        lines = [
            f"策略: {req.strategy_name}",
            f"选股器: {req.selector_name}",
            f"标的: {req.symbol}.{req.exchange.value}",
            f"动作: {action}",
            f"交易日期: {signal_time.date().isoformat()}",
            f"参考价格: {req.price:.2f}",
            f"触发原因: {req.reason}",
        ]
        if req.volume:
            lines.extend(
                [
                    f"建议股数: {req.volume:g}",
                    f"参考金额: {(req.suggested_notional or 0):.2f}",
                    f"ATR: {(req.atr or 0):.4f}",
                    f"止损价: {(req.stop_loss or 0):.4f}",
                    f"目标风险金额: {(req.risk_amount or 0):.2f}",
                ]
            )
        lines.extend(
            [f"风险提示: {req.risk_note}", "", "下单前请人工复核价格、仓位和账户状态。"]
        )
        message.set_content("\n".join(lines), charset="utf-8")
        with self.smtp_factory(self.smtp_server, self.smtp_port) as smtp:
            if self.smtp_username:
                smtp.login(self.smtp_username, self.smtp_password)
            smtp.send_message(message)

    def _append_csv(self, req: AlertOrderRequest, result: AlertResultData) -> None:
        path = self.orders_dir.joinpath(f"order_intents_{result.datetime:%Y%m}.csv")
        new_file = not path.exists()
        with path.open("a", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=self.fieldnames)
            if new_file:
                writer.writeheader()
            writer.writerow(
                {
                    "datetime": result.datetime.isoformat(),
                    "orderid": result.orderid,
                    "signal_key": result.signal_key,
                    "selector_name": result.selector_name,
                    "strategy_name": result.strategy_name,
                    "vt_symbol": result.vt_symbol,
                    "action": result.action,
                    "price": result.price,
                    "volume": result.volume,
                    "suggested_notional": req.suggested_notional,
                    "atr": req.atr,
                    "stop_loss": req.stop_loss,
                    "risk_amount": req.risk_amount,
                    "status": result.status.value,
                    "reason": result.reason,
                    "risk_note": result.risk_note,
                    "error": result.error,
                }
            )

    def wait_for_idle(self, timeout: float | None = None) -> bool:
        with self._lock:
            futures = list(self.futures)
        if not futures:
            return True
        _, pending = wait(futures, timeout=timeout)
        return not pending

    def subscribe(self, req: SubscribeRequest) -> None:
        del req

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
        self.executor.shutdown(wait=True, cancel_futures=False)
