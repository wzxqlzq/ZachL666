"""Next available regular-session open fills. No bar high/low/close is consulted."""

from dataclasses import dataclass, replace
from datetime import datetime
from math import floor

from ..config import PortfolioConfig
from ..data.actions import Action
from ..portfolio import Account, Position
from ..strategies import Signal


@dataclass
class Order:
    symbol: str
    side: str
    signal_time: datetime
    requested: int
    status: str = "PENDING"
    reason: str = ""
    time: datetime | None = None
    open_price: float | None = None
    fill_price: float | None = None
    filled: int = 0
    commission: float = 0
    stop: float | None = None


class Simulator:
    def __init__(self, config: PortfolioConfig, account: Account) -> None:
        self.config = config
        self.account = account
        self.orders: list[Order] = []
        self.pending: dict[str, tuple[Signal, Order]] = {}

    def submit(self, signal: Signal) -> None:
        if signal.symbol in self.pending:
            raise ValueError("Duplicate pending order")
        order = Order(signal.symbol, signal.side, signal.time, signal.requested)
        self.orders.append(order)
        self.pending[signal.symbol] = (signal, order)

    def adjust(self, event: Action) -> None:
        """Keep original signal immutable; resize an overnight order in ex-day units."""
        s = event.symbol
        if s not in self.pending:
            return
        signal, order = self.pending[s]
        if signal.side == "BUY":
            distance = signal.stop_distance * event.multiplier
            lot = self.config.lots[s]
            if signal.risk and distance:
                order.requested = floor(signal.risk / distance / lot) * lot
            self.pending[s] = (
                replace(signal, requested=order.requested, stop_distance=distance),
                order,
            )
        elif s in self.account.positions:
            order.requested = self.account.positions[s].shares

    def on_open(self, stamp: datetime, prices: dict[str, float]) -> None:
        pending = sorted(
            self.pending.values(),
            key=lambda pair: (pair[0].side != "SELL", pair[0].symbol),
        )
        for signal, order in pending:
            symbol = signal.symbol
            if stamp < signal.time or symbol not in prices:
                continue
            pos = self.account.positions.get(symbol)
            buy = signal.side == "BUY"
            if (
                not buy
                and pos
                and (
                    (
                        self.config.rules.t_plus_one
                        and stamp.date() <= pos.entry_time.date()
                    )
                    or (pos.locked_until and stamp.date() < pos.locked_until)
                )
            ):
                continue
            del self.pending[symbol]
            order.time = stamp
            order.open_price = prices[symbol]
            execution = self.config.execution
            rate = execution.commission_bps / 10_000
            price = prices[symbol] * (
                1 + (1 if buy else -1) * execution.slippage_bps / 10_000
            )
            if buy:
                if pos:
                    order.status, order.reason = "REJECTED", "already_long"
                    continue
                lot = self.config.lots[symbol]
                affordable = floor(self.account.cash / (price * (1 + rate)) / lot) * lot
                quantity = min(signal.requested, affordable)
                if quantity <= 0:
                    order.status = "REJECTED"
                    order.reason = (
                        "risk_below_lot"
                        if not signal.requested
                        else "insufficient_cash"
                    )
                    continue
                if quantity < signal.requested:
                    order.reason = "cash_limited"
                fee = quantity * price * rate
                order.stop = max(0, price - signal.stop_distance)
                self.account.cash = max(0.0, self.account.cash - quantity * price - fee)
                self.account.positions[symbol] = Position(
                    symbol, quantity, stamp, price, fee, order.stop
                )
                self.account.marks[symbol] = price
            else:
                if not pos:
                    order.status, order.reason = "REJECTED", "no_position"
                    continue
                quantity = pos.shares
                fee = quantity * price * rate
                self.account.cash += quantity * price - fee
                self.account.trades.append(pos.trade(price, stamp, fee, signal.reason))
                del self.account.positions[symbol]
            order.status = "FILLED"
            order.fill_price = price
            order.commission = fee
            order.filled = quantity

    def cancel_unselected(self, candidates: set[str], stamp: datetime) -> None:
        for symbol, (signal, order) in list(self.pending.items()):
            if signal.side == "BUY" and symbol not in candidates:
                order.status, order.reason, order.time = "CANCELLED", "left_pool", stamp
                del self.pending[symbol]

    def finish(self) -> None:
        for _, order in self.pending.values():
            order.status, order.reason = "EXPIRED", "end_of_backtest"
        self.pending.clear()
