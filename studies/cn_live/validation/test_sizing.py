"""Isolated funded books and a local SMTP double. No broker or external email."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
import json
import smtplib
from uuid import uuid4

import pytest

from studies.cn_live.experiments import alerts
from studies.cn_live.experiments.ledger import Ledger, TZ, UNIT
from studies.cn_live.experiments.server import App
from studies.cn_live.strategies import bridge, sizing

S = "600015.SSE"
B = "601668.SSE"
DAY = "2026-12-21"
NEXT = "2026-12-22"
CLOCK = datetime(2026, 12, 21, 17, 0, tzinfo=TZ)
MAIL = dict(sender="origin@example.com", recipient="journal@example.com", enabled=True)
MARKET = {s: dict(price=10 * UNIT, name="测试股票") for s in (S, B, "688123.SSE")}
POLICY = bridge.load(bridge.BASE / "rules.json")["policy"]
CONTEXT = dict(market=MARKET, rows={}, policy=POLICY)


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "test.sqlite")


def fund(ledger, value, kind="calibrate"):
    ledger.funds(
        dict(
            amount=str(value),
            key=str(uuid4()),
            kind=kind,
            version=ledger.state(MARKET)["funds"]["version"],
        )
    )


def ticket(symbol=S, **kw):
    options = dict(
        side="BUY",
        day=NEXT,
        symbol=symbol,
        reason="entry",
        signal=DAY,
        submitted=999999,
        limit=10,
        atr=0.5,
    )
    options.update(kw)
    return options


def ingest(ledger, *tickets, number="101", date=DAY):
    p = dict(
        guard02=dict(orders=[], conditional=list(tickets)), asof=date, number=number
    )
    signals = list(bridge.tickets(p))
    for signal in signals:
        signal["cap"] = 0.24
    ledger.ingest(number, "digest" + number, date, signals, CONTEXT)


def by_symbol(ledger):
    return {
        t["symbol"]: t
        for t in reversed(ledger.state(MARKET)["trades"])
        if t["status"] == "pending" and t["source"] != "manual"
    }


def manual(ledger, qty=100, side="BUY", symbol=S):
    ledger.manual(
        dict(key=str(uuid4()), qty=qty, price="10", symbol=symbol, side=side), MARKET
    )
    return next(
        t
        for t in ledger.state(MARKET)["trades"]
        if t["source"] == "manual" and t["status"] == "pending"
    )


def fill(ledger, t, action="confirm"):
    ledger.resolve(
        dict(
            id=t["id"],
            signal=t["signal"],
            source=t["source"],
            price=10,
            qty=t["planned_qty"],
            action=action,
            version=ledger.state(MARKET)["funds"]["version"],
        )
    )


def test_trigger_allocates_by_real_cash_and_nav(ledger):
    fund(ledger, 100000)
    ingest(ledger, ticket())
    t = by_symbol(ledger)[S]
    assert t["planned_qty"] == 1000
    assert t["reserved"] == 10010 * UNIT + 1000
    assert t["signal_assets"] == 100000 * UNIT
    assert ledger.state(MARKET)["funds"]["cash"] == 100000 * UNIT
    fund(ledger, 50000, "withdraw")
    assert by_symbol(ledger)[S]["planned_qty"] == 500
    fund(ledger, 10000, "deposit")
    assert by_symbol(ledger)[S]["planned_qty"] == 600
    assert ledger.state(MARKET)["positions"][0]["projected"] == 600
    fund(ledger, 0)
    assert by_symbol(ledger)[S]["planned_qty"] == 0


def test_cash_priority_held_oversell_and_manual_reservations(ledger):
    fund(ledger, 100000)
    fill(ledger, manual(ledger, 8500, symbol="688123.SSE"))
    # No proceeds from this unconfirmed sale. Manual holding risk also uses budget.
    manual(ledger, 8500, "SELL", "688123.SSE")
    ingest(ledger, ticket(B), ticket(S))
    assert not any(
        t["planned_qty"] for t in by_symbol(ledger).values() if t["side"] == "BUY"
    )
    assert "组合风险" in by_symbol(ledger)[S]["explanation"]


def test_multiple_pending_and_no_double_spend(ledger):
    fund(ledger, 100000)
    # Reserve a manual buy with low notional relative to the account.
    hold = manual(ledger, 500)
    ingest(ledger, ticket(B), ticket(S))
    assert not by_symbol(ledger)[S]["planned_qty"]
    fill(ledger, hold, "skip")
    assert by_symbol(ledger)[S]["planned_qty"] == 1000
    second = manual(ledger, 100)
    fill(ledger, second)
    assert by_symbol(ledger)[S]["planned_qty"] == 0
    assert by_symbol(ledger)[B]["planned_qty"] == 1000
    ingest(
        ledger,
        ticket(S, side="SELL", reason="stop", signal=NEXT, day="2026-12-23"),
        number="102",
        date=NEXT,
    )
    sell = next(t for t in ledger.state(MARKET)["trades"] if t["side"] == "SELL")
    assert sell["planned_qty"] == 100


def test_simultaneous_signals_reserve_limit_and_costs(ledger):
    fund(ledger, 10000)
    names = [f"6000{n:02}.SSE" for n in range(5)]
    ctx = dict(CONTEXT, market={s: MARKET[S] for s in names})
    primary = dict(
        orders=[],
        conditional=[
            ticket(s, atr=0.01, submitted=0, reason="cash") for s in reversed(names)
        ],
    )
    signals = list(bridge.tickets(dict(guard02=primary, asof=DAY, number="101")))
    for t in signals:
        t["cap"] = 0.24
    ledger.ingest("101", "d", DAY, signals, ctx)
    trades = sorted(ledger.state(ctx["market"])["trades"], key=lambda t: t["symbol"])
    assert [t["planned_qty"] for t in trades] == [200, 200, 200, 200, 100]
    assert sum(t["reserved"] for t in trades) < 10000 * UNIT
    assert "剩余现金" in trades[-1]["explanation"]
    assert sizing.reserve(S, 10 * UNIT, 100) == 10055100
    assert sizing.affordable(S, 10 * UNIT, 200, 10055099) == 0
    assert sizing.affordable(S, 10 * UNIT, 200, 10055100) == 100
    assert sizing.lots("688123.SSE", 199) == 0
    assert sizing.lots("688123.SSE", 278) == 278
    assert sizing.lots("300123.SZSE", 299) == 200


def test_missing_inputs_and_small_order(ledger):
    ingest(ledger, ticket(atr=None), ticket(B))
    assert all(t["planned_qty"] == 0 for t in by_symbol(ledger).values())
    assert "未校准" in by_symbol(ledger)[S]["explanation"]
    fund(ledger, 5000)
    assert "波动" in by_symbol(ledger)[S]["explanation"]
    assert by_symbol(ledger)[B]["planned_qty"] == 0
    assert "最低买入" in by_symbol(ledger)[B]["explanation"]


def test_ceiling_uses_current_close_and_not_intraday(ledger):
    assert sizing.entry_cap([(10, 10, 10)] * 21, POLICY) == 0.27
    assert sizing.entry_cap([(11, 9, 10)] * 21, POLICY) == 0.21
    assert sizing.entry_cap([(10, 9.75, 10)] * 21, POLICY) == 0.24
    app = App(ledger, mail=MAIL)
    fund(ledger, 100000)
    close = app.bridge.current
    p = dict(close["paper"], number="099", asof=NEXT)
    signals = list(
        bridge.tickets(dict(p, guard02=dict(orders=[], conditional=[ticket(atr=0.01)])))
    )
    app.bridge.apply(dict(close, paper=p, signals=signals, digest="synthetic"))
    t = app.state()["trades"][0]
    assert 2100 <= t["planned_qty"] <= 2700
    assert t["planned_qty"] % 100 == 0
    app.bridge.live[S] = {"price": 16 * UNIT}
    assert app.state()["trades"] == [t]


@pytest.fixture
def smtp(monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "now", lambda: CLOCK)

    class Client:
        def noop(self):
            return (250, b"ok")

        def send_message(self, mail):
            sent.append(mail)

    @contextmanager
    def connect(config):
        yield Client()

    monkeypatch.setattr(alerts, "connect", connect)
    return sent


def test_mail_matches_real_plan_exactly_once_with_replay(ledger, smtp):
    fund(ledger, 100000)
    service = alerts.Alerts(ledger, MAIL)
    ingest(ledger, ticket())
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: service.deliver(), range(2)))
    t = by_symbol(ledger)[S]
    assert t["mail_state"] == "sent" and t["mail_qty"] == t["planned_qty"] == 1000
    assert len(smtp) == 1
    body = smtp[0].get_content()
    assert "实盘建议买入 1,000 股" in body and "10,010.10 元" in body
    assert "999999" not in body and "100,000" not in body
    fund(ledger, 50000)
    assert by_symbol(ledger)[S]["planned_qty"] == 500
    assert by_symbol(ledger)[S]["mail_qty"] == 1000
    ingest(ledger, ticket(), number="102", date=NEXT)
    reopened = Ledger(ledger.path)
    ingest(reopened, ticket(), number="102", date=NEXT)
    again = alerts.Alerts(reopened, MAIL)
    assert not again.deliver()
    assert len(smtp) == 1


def test_disabled_manual_skipped_expired_and_no_balance(ledger, smtp):
    service = alerts.Alerts(ledger, dict(MAIL, enabled=False))
    manual(ledger, symbol=B)
    ingest(ledger, ticket())
    assert not service.deliver()
    assert MAIL["recipient"] not in json.dumps(service.state())
    service.toggle(True)
    assert service.deliver()
    assert len(smtp) == 1 and "未校准" in smtp[0].get_content()
    ingest(ledger, ticket(B, signal="2026-12-18", day=DAY), number="102", date=NEXT)
    assert not service.deliver()
    ingest(ledger, ticket(B), number="103", date="2026-12-23")
    fill(ledger, by_symbol(ledger)[B], "skip")
    assert not service.deliver()
    assert len(smtp) == 1


def test_email_failures_do_not_change_book(ledger, smtp, monkeypatch):
    fund(ledger, 100000)
    service = alerts.Alerts(ledger, MAIL)
    ingest(ledger, ticket())

    @contextmanager
    def unavailable(config):
        raise smtplib.SMTPAuthenticationError(535, b"no")
        yield

    monkeypatch.setattr(alerts, "connect", unavailable)
    assert service.deliver()
    assert by_symbol(ledger)[S]["mail_state"] == "failed"
    assert ledger.state(MARKET)["funds"]["cash"] == 100000 * UNIT
    service.toggle(False)
    with pytest.raises(ValueError, match="登录失败"):
        service.toggle(True)
    assert not service.state()["enabled"]

    class Uncertain:
        def noop(self):
            return (250, b"ok")

        def send_message(self, mail):
            raise TimeoutError()

    @contextmanager
    def lost(config):
        yield Uncertain()

    monkeypatch.setattr(alerts, "connect", lost)
    service.toggle(True)
    assert service.deliver()
    assert by_symbol(ledger)[S]["mail_state"] == "unknown"
    assert not service.deliver()
    assert not smtp


def test_claim_reads_current_version_and_suppresses_cancelled(ledger, smtp):
    fund(ledger, 100000)
    service = alerts.Alerts(ledger, MAIL)
    ingest(ledger, ticket())
    key = service.next_trade(CLOCK)
    fund(ledger, 50000)
    assert service.claim(key, CLOCK)["planned_qty"] == 500
    reset = alerts.Alerts(ledger, MAIL)
    assert by_symbol(ledger)[S]["mail_state"] == "unknown"
    assert not reset.deliver()
    assert not smtp


def test_sales_fraction_and_same_symbol_reserved_once(ledger):
    fund(ledger, 100000)
    fill(ledger, manual(ledger, 1500))
    manual(ledger, 200, side="SELL")
    sell = ticket(side="SELL", reason="reduce_cap", submitted=100)
    primary = dict(orders=[], conditional=[sell], held=[dict(symbol=S, shares=300)])
    signals = list(bridge.tickets(dict(guard02=primary, asof=DAY, number="101")))
    ledger.ingest("101", "d", DAY, signals, CONTEXT)
    assert by_symbol(ledger)[S]["planned_qty"] == 500
    assert sizing.sell_quantity(by_symbol(ledger)[S], 1200) == 400


def test_transient_failure_backoff_and_expiry(ledger, smtp, monkeypatch):
    fund(ledger, 100000)
    service = alerts.Alerts(ledger, MAIL)
    ingest(ledger, ticket())

    @contextmanager
    def offline(config):
        raise ConnectionError()
        yield

    monkeypatch.setattr(alerts, "connect", offline)
    assert service.deliver()
    assert not service.deliver()
    assert by_symbol(ledger)[S]["mail_state"] == "queued"
    monkeypatch.setattr(alerts, "now", lambda: datetime(2026, 12, 22, 9, 30, tzinfo=TZ))
    assert not service.deliver()
    assert by_symbol(ledger)[S]["mail_state"] == "expired"
    assert smtp == []


def test_does_not_email_manual_or_offline_booking(ledger, smtp):
    app = App(ledger, offline=True, mail=MAIL)
    assert not app.state()["alerts"]["configured"]
    with pytest.raises(ValueError):
        app.post("/api/alerts", dict(enabled=True))
    manual(ledger)
    assert not app.alerts.deliver()
    assert not smtp
