"""Synchronous event replay. Each timestamp is processed as a portfolio-wide batch."""

from dataclasses import dataclass
from datetime import date

from vnpy.trader.object import BarData
from ..config import PortfolioConfig, TurtleSettings
from ..data import History
from ..execution import Order, Simulator
from ..portfolio import Account
from ..selectors import FixedPool
from ..strategies import Context, Signal, Strategy, Turtle


@dataclass
class Result:
    config: PortfolioConfig
    account: Account
    signals: list[Signal]
    orders: list[Order]


def replay(
    config: PortfolioConfig,
    settings: TurtleSettings,
    history: History,
    strategy: Strategy | None = None,
) -> Result:
    if history.blocked:
        raise ValueError("Insufficient data for this market")
    account = Account(config.initial_cash)
    broker = Simulator(config, account)
    model = strategy or Turtle(settings)
    pool = FixedPool(config.lots)
    signals: list[Signal] = []
    emitted: set[tuple[date, str, str]] = set()
    first_session = min(history.sessions)
    completed: dict[str, list[BarData]] = {
        s: [b for d, b in sorted(history.daily[s].items()) if d < first_session]
        for s in pool.symbols
    }

    for day, slots in sorted(history.sessions.items()):
        symbols = pool.select(day)
        account.pay_dividends(day, history.dividends)
        for slot in slots:
            bars = {
                s: history.hourly[s][slot.start]
                for s in symbols
                if slot.start in history.hourly[s]
            }
            broker.on_open(slot.start, {s: b.open_price for s, b in bars.items()})
            account.marks.update({s: b.close_price for s, b in bars.items()})
            account.record(slot.end, set(bars))
            equity = account.equity
            for s, bar in bars.items():
                if s in broker.pending:
                    continue
                pos = account.positions.get(s)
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
        for s in symbols:
            if day in history.daily[s]:
                completed[s].append(history.daily[s][day])

    broker.finish()
    account.trades.extend(
        pos.trade(account.marks[s]) for s, pos in account.positions.items()
    )
    return Result(config, account, signals, broker.orders)
