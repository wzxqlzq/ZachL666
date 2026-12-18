"""Synchronous event replay. Each timestamp is processed as a portfolio-wide batch."""

from dataclasses import dataclass
from collections.abc import Generator
from datetime import date
from vnpy.trader.object import BarData

from ..config import FixedSettings, PortfolioConfig, TradingSettings
from ..data import History
from ..execution import Order, Simulator
from ..portfolio import Account, Entitlements
from ..selectors import Selection, build_schedule
from ..strategies import Context, Signal, Strategy, make_strategy


@dataclass
class Result:
    config: PortfolioConfig
    account: Account
    signals: list[Signal]
    orders: list[Order]


def replay(
    config: PortfolioConfig,
    settings: TradingSettings,
    history: History,
    strategy: Strategy | None = None,
    schedule: dict[date, Selection] | None = None,
) -> Result:
    steps = replay_steps(config, settings, history, strategy, schedule)
    try:
        while True:
            next(steps)
    except StopIteration as done:
        result: Result = done.value
        return result


def replay_steps(
    config: PortfolioConfig,
    settings: TradingSettings,
    history: History,
    strategy: Strategy | None = None,
    schedule: dict[date, Selection] | None = None,
    shared: dict[str, list[BarData]] | None = None,
    day_bars: dict[str, BarData] | None = None,
) -> Generator[date, None, Result]:
    if history.blocked:
        raise ValueError("Insufficient data for this market")
    account = Account(config.initial_cash)
    broker = Simulator(config, account)
    model = strategy or make_strategy(settings)
    universe = sorted(config.lots)
    if schedule is None and config.membership:
        schedule = build_schedule(FixedSettings(), history, market=config)
    candidates = set(universe) if schedule is None else set()
    signals: list[Signal] = []
    emitted: set[tuple[date, str, str]] = set()
    # In lockstep mode the batch driver advances the shared price window.
    completed = history.completed(settings.history) if shared is None else shared
    book = Entitlements(account, history.actions)
    ended: set[str] = set()

    for day, slots in sorted(history.sessions.items()):
        if schedule is not None and day in schedule:
            candidates = set(schedule[day].symbols) - ended
            broker.cancel_unselected(candidates, slots[0].start)
        account.pay_dividends(day, history.dividends)
        account.distribute(day, history.liquidations.get(day, {}))
        book.open(day)
        if day in history.terminals:
            events = history.terminals[day]
            ended.update(events)
            candidates.difference_update(events)
            for symbol in events & broker.pending.keys():
                _, order = broker.pending.pop(symbol)
                order.status, order.reason, order.time = (
                    "CANCELLED",
                    "terminal",
                    slots[0].start,
                )
        account.settle(
            slots[0].start, history.settlements.get(day, {}), config.terminal_policy
        )
        if shared is None:
            history.rebase(completed, day)
        for action in history.actions.get(day, []):
            broker.adjust(action)
        for slot in slots:
            # Removal only disables new entries. Exits and valuations must continue.
            symbols = sorted((candidates | account.positions.keys()) - ended)
            if day_bars is not None:
                bars = {s: day_bars[s] for s in symbols if s in day_bars}
            else:
                bars = {
                    s: observation
                    for s in symbols
                    if (observation := history.execution_bar(s, slot.start)) is not None
                }
            broker.on_open(slot.start, {s: b.open_price for s, b in bars.items()})
            account.marks.update({s: b.close_price for s, b in bars.items()})
            updated = set(bars)
            marked = []
            if history.governed and not history.daily_only and slot == slots[-1]:
                # Use the official session close for valuation only. A missing
                # intraday candle still cannot execute or generate a signal.
                for symbol in sorted(account.positions):
                    daily = history.daily[symbol].get(day)
                    if daily and daily.volume > 0:
                        account.marks[symbol] = daily.close_price
                        if symbol not in updated:
                            marked.append(symbol)
                        updated.add(symbol)
            account.record(slot.end, updated)
            if history.governed:
                account.curve[-1]["close_only"] = ",".join(marked)
            equity = account.equity
            for s, bar in bars.items():
                if s in broker.pending:
                    continue
                pos = account.positions.get(s)
                if not pos and s not in candidates:
                    # This symbol may have just exited at this slot's open.
                    continue
                context = Context(
                    bar,
                    slot.end,
                    completed[s]
                    if shared is not None
                    else completed[s][-settings.history :],
                    equity,
                    config.lots[s],
                    pos.shares if pos else 0,
                    pos.stop if pos else 0,
                )
                signal = model.on_bar(context)
                if signal and (day, s, signal.side) not in emitted:
                    signals.append(signal)
                    emitted.add((day, s, signal.side))
                    broker.submit(signal)
        # Even the final intraday observation of a session uses yesterday's channel.
        if shared is None:
            history.complete(completed, day, settings.history)
        book.close(day)
        yield day

    broker.finish()
    account.trades.extend(
        pos.trade(account.marks[s]) for s, pos in account.positions.items()
    )
    return Result(config, account, signals, broker.orders)
