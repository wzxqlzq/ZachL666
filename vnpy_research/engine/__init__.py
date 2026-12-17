"""Synchronous event replay. Each timestamp is processed as a portfolio-wide batch."""

from dataclasses import dataclass
from datetime import date

from vnpy.trader.object import BarData
from ..config import FixedSettings, PortfolioConfig, TradingSettings
from ..data import History
from ..execution import Order, Simulator
from ..portfolio import Account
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
    first_session = min(history.sessions)
    completed: dict[str, list[BarData]] = {
        s: [b for d, b in sorted(history.daily[s].items()) if d < first_session]
        for s in universe
    }

    for day, slots in sorted(history.sessions.items()):
        if schedule is not None and day in schedule:
            candidates = set(schedule[day].symbols)
            broker.cancel_unselected(candidates, slots[0].start)
        account.pay_dividends(day, history.dividends)
        for slot in slots:
            # Removal only disables new entries. Exits and valuations must continue.
            symbols = sorted(candidates | account.positions.keys())
            bars = {
                s: observation
                for s in symbols
                if (observation := history.execution_bar(s, slot.start)) is not None
            }
            broker.on_open(slot.start, {s: b.open_price for s, b in bars.items()})
            account.marks.update({s: b.close_price for s, b in bars.items()})
            account.record(slot.end, set(bars))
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
                    completed[s][-settings.history :],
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
        for s in universe:
            if day in history.daily[s]:
                completed[s].append(history.daily[s][day])

    broker.finish()
    account.trades.extend(
        pos.trade(account.marks[s]) for s, pos in account.positions.items()
    )
    return Result(config, account, signals, broker.orders)
