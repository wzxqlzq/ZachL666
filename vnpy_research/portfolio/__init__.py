"""One long-only cash account per market, independent of the live account."""

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class Position:
    symbol: str
    shares: int
    entry_time: datetime
    entry_price: float
    entry_fee: float
    stop: float
    dividends: float = 0

    def trade(
        self,
        mark: float,
        exit_time: datetime | None = None,
        exit_fee: float = 0,
        reason: str = "",
    ) -> dict:
        gain = (mark - self.entry_price) * self.shares + self.dividends
        fees = self.entry_fee + exit_fee
        return dict(
            symbol=self.symbol,
            status="CLOSED" if exit_time else "OPEN",
            shares=self.shares,
            entry_time=self.entry_time,
            entry_price=self.entry_price,
            stop=self.stop,
            exit_time=exit_time,
            exit_price=mark if exit_time else None,
            last_price=mark,
            exit_reason=reason,
            dividends=self.dividends,
            commission=fees,
            gross_pnl=gain,
            net_pnl=gain - fees,
            return_pct=100
            * (gain - fees)
            / (self.entry_price * self.shares + self.entry_fee),
        )


@dataclass
class Account:
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    marks: dict[str, float] = field(default_factory=dict)
    trades: list[dict] = field(default_factory=list)
    curve: list[dict] = field(default_factory=list)

    @property
    def market_value(self) -> float:
        return sum(p.shares * self.marks[s] for s, p in self.positions.items())

    @property
    def equity(self) -> float:
        return self.cash + self.market_value

    def pay_dividends(self, day: date, events: dict[tuple[str, date], float]) -> None:
        for symbol, pos in self.positions.items():
            amount = events.get((symbol, day), 0) * pos.shares
            self.cash += amount
            pos.dividends += amount

    def record(self, stamp: datetime, updated: set[str]) -> None:
        self.curve.append(
            dict(
                time=stamp,
                cash=self.cash,
                market_value=self.market_value,
                equity=self.equity,
                positions=len(self.positions),
                stale=",".join(sorted(self.positions.keys() - updated)),
            )
        )
