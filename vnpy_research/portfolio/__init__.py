"""One long-only cash account per market, independent of the live account."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

from ..data.actions import Action, Events


class UnresolvedTerminal(ValueError):
    """Cannot value an actually held security after its listing ends."""


def money(shares: int, value: float) -> float:
    return float(
        (shares * Decimal(str(value))).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    )


@dataclass
class Position:
    symbol: str
    shares: int
    entry_time: datetime
    entry_price: float
    entry_fee: float
    stop: float
    dividends: float = 0
    rights_cost: float = 0
    entry_shares: int = field(init=False)
    locked_until: date | None = None

    def __post_init__(self) -> None:
        self.entry_shares = self.shares

    def trade(
        self,
        mark: float,
        exit_time: datetime | None = None,
        exit_fee: float = 0,
        reason: str = "",
    ) -> dict:
        cost = self.entry_price * self.entry_shares + self.rights_cost
        gain = (mark - self.entry_price) * self.entry_shares + self.dividends
        gain += mark * (self.shares - self.entry_shares) - self.rights_cost
        fees = self.entry_fee + exit_fee
        return dict(
            symbol=self.symbol,
            status="CLOSED" if exit_time else "OPEN",
            shares=self.shares,
            entry_shares=self.entry_shares,
            rights_cost=self.rights_cost,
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
            return_pct=100 * (gain - fees) / (cost + self.entry_fee),
        )


@dataclass
class Account:
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    marks: dict[str, float] = field(default_factory=dict)
    trades: list[dict] = field(default_factory=list)
    curve: list[dict] = field(default_factory=list)
    ledger: list[dict] = field(default_factory=list)
    receivable: float = 0
    claims: dict[str, Position] = field(default_factory=dict)

    def settle(
        self, stamp: datetime, events: dict[str, tuple[float | None, str]], policy: str
    ) -> None:
        for symbol, (price, reason) in events.items():
            pos = self.positions.get(symbol)
            if not pos or not pos.shares:
                continue
            if price is None:
                if policy not in ("zero", "last_mark"):
                    raise UnresolvedTerminal(
                        f"{symbol} {stamp.date()}: unresolved terminal consideration; supply terms or choose an explicit terminal_policy scenario"
                    )
                price = 0.0 if policy == "zero" else self.marks[symbol]
                reason = "terminal_assumption_" + policy
            self.cash += price * pos.shares
            if reason == "liquidation_paid_only":
                self.claims[symbol] = pos
            self.trades.append(pos.trade(price, stamp, reason=reason))
            del self.positions[symbol]

    def distribute(self, day: date, payments: dict[str, float]) -> None:
        """No forward valuation: only the former holder receives cash, on payment."""
        for symbol, per_share in payments.items():
            pos = self.claims.get(symbol)
            if not pos:
                continue
            amount = money(pos.shares, per_share)
            self.cash += amount
            pos.dividends += amount
            trade = next(t for t in reversed(self.trades) if t["symbol"] == symbol)
            trade.update(pos.trade(0, trade["exit_time"], reason=trade["exit_reason"]))
            self.ledger.append(
                dict(
                    day=day,
                    symbol=symbol,
                    ex=None,
                    kind="liquidation_payment",
                    cash_change=amount,
                    shares_added=0,
                    dividend=amount,
                    receivable=self.receivable,
                )
            )

    @property
    def market_value(self) -> float:
        return sum(p.shares * self.marks[s] for s, p in self.positions.items())

    @property
    def equity(self) -> float:
        return self.cash + self.market_value + self.receivable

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
                receivable=self.receivable,
                market_value=self.market_value,
                equity=self.equity,
                positions=len(self.positions),
                stale=",".join(sorted(self.positions.keys() - updated)),
            )
        )


class Entitlements:
    """One per account. Capture ownership after record close, not at payment."""

    def __init__(self, account: Account, events: Events) -> None:
        self.account = account
        self.record: Events = {}
        self.subscribe: Events = {}
        self.ex = events
        self.owners: dict[Action, Position] = {}
        self.prepaid: dict[Action, tuple[int, float]] = {}
        self.due: dict[date, list[tuple[Action, float]]] = {}
        for actions in events.values():
            for a in actions:
                self.record.setdefault(a.record, []).append(a)
                if a.subscribe:
                    self.subscribe.setdefault(a.subscribe, []).append(a)

    def close(self, day: date) -> None:
        for a in self.record.get(day, []):
            pos = self.account.positions.get(a.symbol)
            if pos:
                self.owners[a] = pos

    def log(
        self,
        day: date,
        a: Action,
        kind: str,
        cash: float = 0,
        shares: int = 0,
        dividend: float = 0,
    ) -> None:
        self.account.ledger.append(
            dict(
                day=day,
                symbol=a.symbol,
                ex=a.ex,
                kind=kind,
                cash_change=cash,
                shares_added=shares,
                dividend=dividend,
                receivable=self.account.receivable,
            )
        )

    def open(self, day: date) -> None:
        account = self.account
        for due in sorted(d for d in self.due if d <= day):
            for a, amount in self.due.pop(due):
                account.receivable -= amount
                account.cash += amount
                self.log(day, a, "payment", amount)
        for a in self.subscribe.get(day, []):
            owner = self.owners.get(a)
            if not owner:
                continue
            shares = int(owner.shares * Decimal(str(a.rights)))
            cost = money(shares, a.price)
            if shares and account.cash >= cost:
                account.cash -= cost
                account.receivable += cost
                self.prepaid[a] = shares, cost
                self.log(day, a, "subscribe", -cost)
            else:
                self.log(day, a, "waive")
        for a in self.ex.get(day, []):
            pos = self.owners.pop(a, None)
            if not pos:
                continue
            if account.positions.get(a.symbol) is not pos:
                raise ValueError(f"Position changed between record and ex: {a.symbol}")
            shares, cost = self.prepaid.pop(a, (0, 0.0))
            account.receivable -= cost
            pos.rights_cost += cost
            amount = money(pos.shares, a.cash)
            pos.dividends += amount
            paid = amount
            if a.payment and a.payment > day:
                paid = 0
                account.receivable += amount
                self.due.setdefault(a.payment, []).append((a, amount))
            account.cash += paid
            shares += int(
                pos.shares * (Decimal(str(a.bonus)) + Decimal(str(a.transfer)))
            )
            if shares and a.listing:
                pos.locked_until = max(pos.locked_until or day, a.listing)
            pos.shares += shares
            pos.stop = round(pos.stop * a.multiplier, 10)
            account.marks[a.symbol] = round(account.marks[a.symbol] * a.multiplier, 10)
            self.log(day, a, "ex", paid, shares, amount)
