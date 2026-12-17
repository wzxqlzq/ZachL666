import csv
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event as ThreadEvent
import unittest

from vnpy.event import Event, EventEngine
from vnpy.trader.constant import (
    Direction,
    Exchange,
    Offset,
    OrderType,
    Status,
)
from vnpy.trader.event import EVENT_ORDER, EVENT_TRADE

from vnpy_ashare.base import (
    AlertOrderRequest,
    AlertResultData,
    AlertStatus,
    EVENT_ASHARE_ALERT,
)
from vnpy_ashare.gateway import EmailAlertGateway
from vnpy_ashare.store import AshareStateStore
from vnpy_ashare.utility import CHINA_TZ


class FakeSmtp:
    messages: list = []
    error: Exception | None = None

    def __init__(self, server: str, port: int) -> None:
        self.server = server
        self.port = port

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        del exc_type, exc, traceback

    def login(self, username: str, password: str) -> None:
        del username, password

    def send_message(self, message) -> None:
        if self.error:
            raise self.error
        self.messages.append(message)


class BlockingSmtp(FakeSmtp):
    started = ThreadEvent()
    release = ThreadEvent()

    def send_message(self, message) -> None:
        self.started.set()
        self.release.wait(2)
        super().send_message(message)


def make_request(key: str = "turtle:2026-01-02:000001.SZSE:BUY") -> AlertOrderRequest:
    return AlertOrderRequest(
        symbol="000001",
        exchange=Exchange.SZSE,
        direction=Direction.LONG,
        type=OrderType.LIMIT,
        volume=500,
        price=10.5,
        offset=Offset.OPEN,
        signal_key=key,
        strategy_name="turtle",
        signal_datetime=datetime(2026, 1, 2, 10, 0, tzinfo=CHINA_TZ),
        reason="Breakout above 55-day high",
        risk_note="review",
        suggested_notional=5_250,
        atr=1,
        stop_loss=8.5,
        risk_amount=1_000,
    )


class EmailAlertGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeSmtp.messages = []
        FakeSmtp.error = None
        BlockingSmtp.started.clear()
        BlockingSmtp.release.clear()
        self.temp = TemporaryDirectory()
        root = Path(self.temp.name)
        self.store = AshareStateStore(root / "state.db")
        self.events = EventEngine(interval=0.01)
        self.events.start()
        self.results: list[AlertResultData] = []
        self.orders = []
        self.trades = []
        self.result_ready = ThreadEvent()

        def on_result(event: Event) -> None:
            self.results.append(event.data)
            self.result_ready.set()

        self.events.register(EVENT_ASHARE_ALERT, on_result)
        self.events.register(EVENT_ORDER, lambda event: self.orders.append(event.data))
        self.events.register(EVENT_TRADE, lambda event: self.trades.append(event.data))
        self.gateway = EmailAlertGateway(
            self.events,
            "EMAIL_ALERT",
            store=self.store,
            smtp_factory=FakeSmtp,
        )
        self.gateway.connect(
            {
                "orders_dir": str(root / "orders"),
                "smtp_server": "smtp.test",
                "smtp_port": 465,
                "smtp_sender": "from@test",
                "smtp_receiver": "to@test",
            }
        )

    def tearDown(self) -> None:
        self.gateway.close()
        self.events.stop()
        self.temp.cleanup()

    def wait_result(self) -> AlertResultData:
        self.gateway.wait_for_idle(2)
        self.assertTrue(self.result_ready.wait(2))
        self.result_ready.clear()
        return self.results[-1]

    def test_success_and_duplicate_are_cancelled_without_trade(self) -> None:
        first_id = self.gateway.send_order(make_request())
        first = self.wait_result()
        second_id = self.gateway.send_order(make_request())
        second = self.wait_result()

        self.assertTrue(first_id.startswith("EMAIL_ALERT.ALERT-"))
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(
            (first.status, second.status), (AlertStatus.NEW, AlertStatus.DUPLICATE)
        )
        self.assertEqual(len(FakeSmtp.messages), 1)
        self.assertEqual(self.orders[-1].status, Status.CANCELLED)
        self.assertEqual(self.trades, [])
        rows = []
        for path in self.gateway.orders_dir.glob("*.csv"):
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                rows.extend(csv.DictReader(stream))
        self.assertEqual([row["status"] for row in rows], ["NEW", "DUPLICATE"])

    def test_send_order_returns_before_smtp_completes(self) -> None:
        self.gateway.smtp_factory = BlockingSmtp
        vt_orderid = self.gateway.send_order(make_request("async-key"))
        self.assertTrue(vt_orderid)
        self.assertTrue(BlockingSmtp.started.wait(1))
        self.assertFalse(self.results)
        BlockingSmtp.release.set()
        self.assertEqual(self.wait_result().status, AlertStatus.NEW)

    def test_smtp_failure_is_rejected_and_same_signal_can_retry(self) -> None:
        FakeSmtp.error = RuntimeError("smtp down")
        self.gateway.send_order(make_request("retry-key"))
        failed = self.wait_result()
        self.assertEqual(failed.status, AlertStatus.FAILED)
        self.assertEqual(self.orders[-1].status, Status.REJECTED)

        FakeSmtp.error = None
        self.gateway.send_order(make_request("retry-key"))
        retried = self.wait_result()
        self.assertEqual(retried.status, AlertStatus.NEW)
        self.assertEqual(len(FakeSmtp.messages), 1)

    def test_dry_run_writes_audit_but_not_email_or_dedupe(self) -> None:
        self.gateway.dry_run = True
        self.gateway.send_order(make_request("dry-key"))
        result = self.wait_result()
        self.assertEqual(result.status, AlertStatus.DRY_RUN)
        self.assertEqual(FakeSmtp.messages, [])
        with sqlite3.connect(self.store.path) as connection:
            count = connection.execute(
                "SELECT count(*) FROM alerts WHERE signal_key='dry-key'"
            ).fetchone()[0]
        self.assertEqual(count, 0)

        self.gateway.dry_run = False
        self.gateway.send_order(make_request("dry-key"))
        self.assertEqual(self.wait_result().status, AlertStatus.NEW)


if __name__ == "__main__":
    unittest.main()
