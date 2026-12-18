"""Corporate actions: reference price is not the per-share entitlement."""

from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from vnpy.trader.constant import Exchange
from vnpy.trader.object import BarData

from vnpy_research.analytics import summarize
from vnpy_research.analytics.benchmarks import benchmarks
from vnpy_research.config import (
    Execution,
    MomentumSettings,
    PortfolioConfig,
    TurtleSettings,
)
from vnpy_research.data import History, Quote
from vnpy_research.data.actions import Action, load_actions
from vnpy_research.engine import replay
from vnpy_research.execution import Simulator
from vnpy_research.governance.cn import reconcile
from vnpy_research.markets import MARKETS, Slot
from vnpy_research.portfolio import Account, Entitlements, Position
from vnpy_research.reporting import write_csv, write_json
from vnpy_research.selectors import build_schedule
from vnpy_research.strategies import Signal

S = "600000.SSE"
R = date(2024, 5, 14)
E = R + timedelta(days=1)
P = E + timedelta(days=1)
L = P + timedelta(days=1)
CFG = PortfolioConfig(MARKETS["CN"], 100000, {S: 100}, Execution(0, 0))


def stamp(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 9, 30, tzinfo=CFG.rules.tz)


def bar(d: date, p: float) -> BarData:
    return BarData(
        gateway_name="test",
        symbol="600000",
        exchange=Exchange.SSE,
        datetime=stamp(d),
        open_price=p,
        high_price=p + 1,
        low_price=p - 1,
        close_price=p,
        volume=1000,
    )


def held(cash: float = 1000) -> Account:
    return Account(cash, {S: Position(S, 100, stamp(R), 100, 0, 99)}, {S: 100})


def test_window_asof_warmup_selector_and_raw_execution() -> None:
    days = [R - timedelta(days=2), R - timedelta(days=1), R, E, P, L]
    bars = {
        d: bar(d, p) for d, p in zip(days, [100, 100, 100, 96, 98, 99], strict=True)
    }
    action = Action(S, R, E, 0.95, cash=5, payment=E)
    h = History(
        daily={S: bars},
        sessions={
            d: [Slot(stamp(d), stamp(d) + timedelta(hours=5), stamp(d))]
            for d in [E, P, L]
        },
        daily_only=True,
        actions={E: [action]},
    )

    class Spy:
        def select(self, as_of, daily):
            seen.append((as_of, [b.close_price for b in daily[S]]))
            return (S,)

    seen = []
    build_schedule(MomentumSettings(lookback=1), h, Spy())
    assert seen == [(R, [100, 100]), (E, [95, 96]), (P, [96, 98])]
    cfg = TurtleSettings(entry_window=2, exit_window=1, atr_window=1)
    for _ in range(2):
        result = replay(CFG, cfg, h)
        first = result.signals[0]
        assert first.time.date() == E and first.channel == pytest.approx(95.95)
        assert first.atr == pytest.approx(1.9)
        assert result.orders[0].fill_price == 98
        assert summarize(result)["dividends"] == 0
        assert bars[R].close_price == 100
    del h.sessions[E]
    assert [b.close_price for b in h.completed(2)[S]] == [95, 96]
    assert action.rebase(bars[E]) is bars[E]
    assert (
        Action(S, R, E, 67.86 / 70.84, cash=3, payment=E)
        .rebase(bar(R, 70.84))
        .close_price
        == 67.86
    )


def test_halted_mark_stop_and_late_payment_after_exit() -> None:
    a = Action(S, R, E, 0.95, cash=5, payment=P)
    acc = held()
    book = Entitlements(acc, {E: [a]})
    book.close(R)
    book.open(E)
    assert acc.equity == 11000 and acc.marks[S] == 95
    assert acc.receivable == 500 and acc.cash == 1000
    pos = acc.positions.pop(S)
    assert pos.stop == 94.05
    assert pos.trade(95, stamp(E))["net_pnl"] == 0
    acc.cash += 9500
    book.open(P)
    assert acc.equity == acc.cash == 11000 and acc.receivable == 0


@pytest.mark.parametrize("cash,added", [(1000, 15), (100, 0)])
def test_rights_prepaid_no_leverage_or_free_shares(cash, added):
    a = Action(S, R, P, 0.95, rights=0.15, price=14.43, subscribe=E, listing=L)
    acc = held(cash)
    book = Entitlements(acc, {P: [a]})
    book.close(R)
    book.open(E)
    assert acc.equity == 10000 + cash and acc.cash == pytest.approx(
        cash - added * 14.43
    )
    assert acc.positions[S].shares == 100
    book.open(P)
    pos = acc.positions[S]
    assert pos.shares == 100 + added and not acc.receivable
    assert pos.trade(95)["net_pnl"] == pytest.approx(acc.equity - 10000 - cash)
    assert pos.trade(95)["rights_cost"] == pytest.approx(added * 14.43)
    assert pos.locked_until == (L if added else None)


def test_bonus_and_transfer_adjust_pending_exit_and_benchmark() -> None:
    a = Action(S, R, E, 0.75, cash=2.5, bonus=0.1, transfer=0.2, payment=E, listing=P)
    acc = held()
    book = Entitlements(acc, {E: [a]})
    broker = Simulator(CFG, acc)
    broker.submit(
        Signal(S, stamp(R), "SELL", "breakdown", 100, 101, 1, 11000, 0, 100, 0)
    )
    book.close(R)
    book.open(E)
    broker.adjust(a)
    broker.on_open(stamp(E), {S: 75})
    assert acc.equity == 11000 and acc.cash == 1250 and broker.pending
    broker.on_open(stamp(P), {S: 75})
    assert acc.cash == 11000 and acc.trades[0]["net_pnl"] == 0
    assert broker.orders[0].filled == 130
    h = History(
        daily={S: {R: bar(R, 100), E: bar(E, 75)}},
        actions={E: [a]},
        sessions={R: [], E: []},
        index={R: Quote(stamp(R), 10, 10, 10, 10, 1)},
    )
    assert benchmarks(CFG, h)[-1]["equal_weight_nav"] == 1


def test_event_validation_and_overnight_buy(tmp_path: Path) -> None:
    a = Action(S, R, E, 0.5, transfer=1, listing=E)
    broker = Simulator(CFG, Account(100000))
    sig = Signal(S, stamp(R), "BUY", "breakout", 100, 99, 1, 100000, 1000, 500, 2)
    broker.submit(sig)
    broker.adjust(a)
    broker.on_open(stamp(E), {S: 50})
    assert sig.requested == 500 and broker.orders[0].filled == 1000
    assert broker.orders[0].stop == 49
    path = tmp_path / "cn_actions.csv"
    write_csv(path, [asdict(a)])
    assert load_actions(tmp_path, {S}, R, E) == {E: [a]}
    write_csv(path, [asdict(a), asdict(a)])
    with pytest.raises(ValueError, match="Duplicate"):
        load_actions(tmp_path, {S}, R, E)
    with pytest.raises(ValueError):
        Action(S, R, E, 0.75, rights=0.3, price=0)


def test_reconcile_multiple_same_day_and_fail_closed(tmp_path: Path) -> None:
    record = {
        "实施方案公告日期": str(R),
        "除权日": str(E),
        "股权登记日": str(R),
        "派息日": str(E),
        "转增比例": 0,
        "送股比例": 0,
        "派息比例": 10,
    }
    write_json(tmp_path / f"{S}.cninfo.json", [record, dict(record, 派息比例=20)])
    write_json(
        tmp_path / f"{S}.hfq.json",
        dict(data=[dict(d=str(R), f=1), dict(d=str(E), f=100 / 97)]),
    )
    raw = [Quote(stamp(d), v, v, v, v, 1) for d, v in [(R, 100), (E, 97)]]
    em = dict(
        SECUCODE="600000.SH",
        EX_DIVIDEND_DATE=str(E),
        EQUITY_RECORD_DATE=str(R),
        ASSIGN_PROGRESS="实施分配",
        BONUS_RATIO=None,
        IT_RATIO=None,
        PRETAX_BONUS_RMB=30,
    )
    args = (S, tmp_path, {"bonus": [em], "rights": []}, raw, raw)
    (row,) = reconcile(*args, {E: 0.97}, {E: 97})
    assert row["cash"] == 3 and row["multiplier"] == 0.97
    with pytest.raises(ValueError, match="Unmatched"):
        reconcile(*args, {}, {E: 97})
    with pytest.raises(ValueError, match="mismatch"):
        reconcile(*args, {E: 0.98}, {E: 97})
    em["PRETAX_BONUS_RMB"] = 20
    with pytest.raises(ValueError, match="Unverified"):
        reconcile(*args, {E: 0.97}, {E: 97})
