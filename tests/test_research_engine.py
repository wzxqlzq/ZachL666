"""No IO: golden Turtle rules and time-ordered multi-asset fills."""

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData

from vnpy_research.analytics import summarize
from vnpy_research.config import Execution, PortfolioConfig, TurtleSettings
from vnpy_research.data import History
from vnpy_research.engine import replay
from vnpy_research.markets import MARKETS
from vnpy_research.strategies import Context, Turtle


DAY = date(2026, 6, 17)
CFG = TurtleSettings()
CN = "600000.SSE"
SECOND = "600001.SSE"
HK = "00700.SEHK"
US = "AAPL.NASDAQ"


def bar(vt: str, stamp: datetime, price: float, daily: bool = False) -> BarData:
    ticker, venue = vt.split(".")
    return BarData(
        symbol=ticker,
        exchange=Exchange(venue),
        gateway_name="TEST",
        datetime=stamp,
        interval=Interval.DAILY if daily else Interval.HOUR,
        open_price=price,
        high_price=10 if daily else price,
        low_price=9 if daily else price,
        close_price=price,
        volume=100,
    )


def example(
    code: str, lots: dict[str, int], cash: float = 100_000
) -> tuple[PortfolioConfig, History]:
    rules = MARKETS[code]
    schedule = rules.sessions(DAY, DAY + timedelta(days=1))
    h = History(sessions=schedule)
    slots = [s for periods in schedule.values() for s in periods]
    for vt in lots:
        h.daily[vt] = {}
        for i in range(55):
            b = bar(vt, slots[0].start - timedelta(days=i + 1), 9.5, True)
            h.daily[vt][b.datetime.date()] = b
        h.hourly[vt] = {s.start: bar(vt, s.start, 10.5) for s in slots}
    return PortfolioConfig(rules, cash, lots, Execution(0, 0)), h


def test_missing_tail_marks_position_without_signal_or_fill() -> None:
    cfg, h = example("US", {US: 1})
    h.governed = True
    slots = h.sessions[DAY]
    h.sessions = {DAY: slots}
    del h.hourly[US][slots[-1].start]
    h.daily[US][DAY] = bar(US, slots[0].start, 7.0)
    result = replay(cfg, CFG, h)
    assert len(result.orders) == len(result.signals) == 1
    assert result.account.curve[-1]["close_only"] == US
    assert result.account.curve[-1]["stale"] == ""
    assert result.account.marks[US] == 7.0
    assert result.account.curve[-2]["equity"] > result.account.curve[-1]["equity"]


def test_golden_breakout_excludes_today_and_requires_full_history() -> None:
    _, h = example("CN", {CN: 100})
    s = h.sessions[DAY][0]
    daily = sorted(h.daily[CN].values(), key=lambda b: b.datetime)
    buy = Context(h.hourly[CN][s.start], s.end, daily, 100_000, 100)
    strategy = Turtle(CFG)
    assert strategy.on_bar(replace(buy, daily=daily[1:])) is None
    assert strategy.on_bar(replace(buy, bar=bar(CN, s.start, 10))) is None
    daily.append(bar(CN, s.start, 12))
    signal = strategy.on_bar(buy)
    assert signal and (
        signal.requested,
        signal.risk,
        signal.atr,
        signal.stop_distance,
    ) == (500, 1000, 1, 2)
    assert (
        strategy.on_bar(replace(buy, shares=500, stop=8.5, bar=bar(CN, s.start, 9)))
        is None
    )
    exit_signal = strategy.on_bar(
        replace(buy, shares=500, stop=8.5, bar=bar(CN, s.start, 8.99))
    )
    assert exit_signal and exit_signal.reason == "breakdown"
    stopped = strategy.on_bar(
        replace(buy, shares=500, stop=9.25, bar=bar(CN, s.start, 9.25))
    )
    assert stopped and stopped.reason == "fixed_stop"


@pytest.mark.parametrize(
    ("code", "symbol", "lot", "volume"),
    [("CN", CN, 100, 500), ("HK", HK, 300, 300), ("US", US, 1, 501)],
)
def test_fill_gap_and_settlement(code: str, symbol: str, lot: int, volume: int) -> None:
    cfg, h = example(code, {symbol: lot}, 100_200)
    day1, day2 = h.sessions.values()
    b = h.hourly[symbol][day1[1].start]
    b.open_price = b.high_price = 12
    b.close_price = b.low_price = 10
    # The first day's high is part of tomorrow's channel, preventing re-entry.
    h.daily[symbol][DAY] = bar(symbol, day1[0].start, 12)
    h.daily[symbol][DAY].low_price = 10
    result = replay(cfg, CFG, h)
    entry, exit_order = result.orders
    assert entry.filled == volume
    assert entry.signal_time == day1[0].end and entry.time == day1[1].start
    assert entry.stop == 10 and exit_order.signal_time == day1[1].end
    assert exit_order.time == (day2[0].start if code == "CN" else day1[2].start)
    assert not result.account.positions
    assert result.account.cash == 100_200 - 1.5 * volume
    assert summarize(result)["closed"] == 1


def test_cash_competition_fees_and_expiry() -> None:
    cfg, h = example("CN", {SECOND: 100, CN: 100}, 10_000)
    cfg = replace(cfg, execution=Execution(5, 5))
    result = replay(cfg, replace(CFG, risk_per_trade=0.20), h)
    first, second, retry = result.orders
    assert (first.symbol, first.filled, first.reason) == (CN, 900, "cash_limited")
    assert first.fill_price == pytest.approx(10.5 * 1.0005)
    assert first.commission == pytest.approx(10.5 * 1.0005 * 900 * 0.0005)
    assert second.status == retry.status == "REJECTED"
    assert second.signal_time.date() < retry.signal_time.date()
    assert 0 < result.account.cash < 100 * 10.5
    assert summarize(result)["open"] == 1

    slots = [s for day in h.sessions.values() for s in day]
    h.hourly[CN] = {slots[-1].start: bar(CN, slots[-1].start, 11)}
    h.hourly[SECOND] = {}
    assert replay(cfg, CFG, h).orders[0].status == "EXPIRED"


def test_stale_dividend_and_no_future_fill() -> None:
    cfg, h = example("CN", {CN: 100})
    day1, day2 = h.sessions.values()
    del h.hourly[CN][day1[1].start]
    del h.hourly[CN][day1[3].start]
    h.dividends[CN, DAY] = 2
    h.dividends[CN, day2[0].start.date()] = 0.51
    result = replay(cfg, CFG, h)
    assert result.orders[0].time == day1[2].start
    assert result.account.curve[3]["stale"] == CN
    assert result.account.equity == 100_255
    assert summarize(result)["dividends"] == 255


def test_next_day_change_cannot_alter_earlier_signals() -> None:
    cfg, h = example("CN", {CN: 100})
    day1, day2 = h.sessions.values()
    ref = replay(cfg, CFG, h)
    for slot in day2:
        h.hourly[CN][slot.start] = bar(CN, slot.start, 1)
    changed = replay(cfg, CFG, h)
    assert changed.signals[0] == ref.signals[0]
    assert changed.account.curve[: len(day1)] == ref.account.curve[: len(day1)]
    assert changed.orders[1].time == day2[1].start


def test_sell_before_buy_releases_cash() -> None:
    cfg, h = example("US", {US: 1, "MSFT.NASDAQ": 1}, 10_000)
    slots = h.sessions[DAY]
    for s in slots:
        h.hourly["MSFT.NASDAQ"][s.start] = bar(
            "MSFT.NASDAQ", s.start, 9.9 if s == slots[0] else 11
        )
        if s != slots[0]:
            h.hourly[US][s.start] = bar(US, s.start, 8)
    result = replay(cfg, replace(CFG, risk_per_trade=0.2), h)
    filled = [o for o in result.orders if o.time == slots[2].start]
    assert {o.side for o in filled} == {"SELL", "BUY"}
    assert all(o.filled > 0 for o in filled)
    assert result.account.cash >= 0
