"""Up to four separate long entries, one common stop and one closing order."""

from dataclasses import dataclass
from datetime import date
from math import floor, fsum
from studies.cn_cross.strategies.refill import Refill

# fraction of signal equity for the initial unit, step in initial ATRs
POLICIES = {
    "A": (0.01, 0),
    "H": (0.005, 0),
    "Q": (0.0025, 0),
    "B": (0.01, 0.5),
    "C": (0.005, 0.5),
    "D": (0.0025, 0.5),
    "E": (0.005, 1),
    "L": (0.005, 0.5),
    "R": (0.005, 0.5),
    "S": (0.01, 0.5),
    "P": (0.005, 0.5),
    "O": (0.005, 0.5),
}


@dataclass
class Ladder:
    entry: date
    n: float
    step: float
    unit: int
    equity: float
    legs: list
    expired: bool = False

    @property
    def line(self):
        return self.legs[-1][0] + self.step * self.n

    def eligible(self, mode, close, prior):
        return (
            self.step > 0
            and len(self.legs) < 4
            and not self.expired
            and close >= self.line
        )

    def risk(self, stop):
        return fsum((price - stop) * qty for price, qty in self.legs)

    def limits(self, mode, fill, stop, cash):
        revised = stop if mode in ("L", "J", "G") else max(stop, fill - 2 * self.n)
        cash_qty = floor(cash / (fill * 1.0005) / 100) * 100
        risk_qty = self.unit
        if mode in ("R", "S", "J"):
            available = self.equity * 0.01 - self.risk(revised)
            risk_qty = max(0, floor(available / (fill - revised) / 100) * 100)
        qty = min(self.unit, cash_qty, risk_qty)
        if mode == "G" and qty:
            cost = fsum(p * q for p, q in self.legs) + fill * qty
            shares = sum(q for _, q in self.legs) + qty
            revised = max(stop, (cost - self.equity * 0.01) / shares)
        return qty, revised, cash_qty, risk_qty


class Pyramid(Refill):
    def new_ticket(self, d, sig, order):
        return Ladder(
            d,
            sig.stop_distance / 2,
            0.5 if self.mode in ("G", "J") else POLICIES[self.mode][1],
            order.filled if self.mode == "P" else order.requested,
            sig.equity,
            [(order.fill_price, order.filled)],
        )

    def attempt(self, now, bars):
        for s in sorted(self.waiting):
            day, close, _ = self.waiting[s]
            t = self.original[s]
            a = self.a
            pos = a.positions[s]
            layer = len(t.legs) + 1
            assert t.entry <= day < now.date() and layer <= 4 and close >= t.line
            cash = a.cash
            previous = pos.stop
            trigger = t.line
            last = t.legs[-1][0]
            qty = 0
            fee = 0.0
            fill = eligible = risk_qty = cash_qty = net = None
            if t.expired:
                reason = "ex"
            elif s not in self.pool:
                reason = "left_pool"
            elif s not in bars:
                reason = "no_quote"
            else:
                fill = bars[s].open_price * 1.0005
                if fill < last and self.mode != "O":
                    reason = "price"
                else:
                    qty, eligible, cash_qty, risk_qty = t.limits(
                        self.mode, fill, previous, cash
                    )
                    reason = "filled" if qty else ("cash" if cash_qty == 0 else "risk")
            if qty:
                assert pos.shares == pos.entry_shares == sum(q for _, q in t.legs)
                assert qty % 100 == 0 and 0 < qty <= t.unit
                paid = qty * fill
                fee = paid * 0.0005
                assert cash + 1e-6 >= paid + fee
                a.cash = max(0.0, cash - paid - fee)
                pos.entry_price = (pos.entry_price * pos.entry_shares + paid) / (
                    pos.entry_shares + qty
                )
                pos.shares += qty
                pos.entry_shares += qty
                pos.entry_fee += fee
                pos.stop = eligible
                t.legs.append((fill, qty))
                net = t.risk(pos.stop) / t.equity
                assert self.mode not in ("R", "S", "G", "J") or net <= 0.0100000001
            self.log.append(
                dict(
                    symbol=s,
                    entry=t.entry,
                    signal=day,
                    day=now.date(),
                    layer=layer,
                    close=close,
                    last=last,
                    atr=t.n,
                    line=trigger,
                    unit=t.unit,
                    initial=t.legs[0][1],
                    cash=cash,
                    fill=fill,
                    cash_qty=cash_qty,
                    risk_qty=risk_qty,
                    qty=qty,
                    fee=fee,
                    old_stop=previous,
                    stop=pos.stop,
                    net_risk=net,
                    reason=reason,
                )
            )
        self.waiting.clear()
