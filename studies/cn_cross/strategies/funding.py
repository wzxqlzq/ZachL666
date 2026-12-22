"""Vary initial unit size, buying power and single-name limits only in private books."""

from math import floor
from vnpy_research.execution import Simulator
from vnpy_research.portfolio import Position
from studies.cn_cross.strategies.refill import Refill
from studies.cn_cross.strategies.pyramid import Ladder

RATES = {
    "100": 0.01,
    "075": 0.0075,
    "050": 0.005,
    "035": 0.0035,
    "025": 0.0025,
    "0125": 0.00125,
}
CAPS = {"cap20": 0.20, "cap30": 0.30, "cap40": 0.40}
POLICY = {
    f + q + r: (rate, 0.5 if q == "P" else 0.0)
    for r, rate in RATES.items()
    for f in "FU"
    for q in "SP"
}
POLICY.update({s: (0.01, 0.5) for s in [*CAPS, "taper"]})
POLICY.update(freepool=(0.005, 0.5), late=(0.005, 0.5))
OLD = {
    "FS100": "A",
    "FS050": "H",
    "FS025": "Q",
    "FP100": "B",
    "FP050": "C",
    "FP025": "D",
}


def lots(cash, price):
    return floor(cash / price / 100) * 100


class Credit(Simulator):
    def __init__(self, cfg, account, name):
        super().__init__(cfg, account)
        self.name = name

    def opening_limit(self, sig, px):
        if self.name in CAPS:
            return lots(self.account.curve[-1]["equity"] * CAPS[self.name], px)
        return None

    def on_open(self, stamp, prices):
        a = self.account
        sells = {
            s: p
            for s, p in prices.items()
            if s in self.pending and self.pending[s][0].side == "SELL"
        }
        if sells:
            return super().on_open(stamp, sells)
        for s in sorted(prices.keys() & self.pending.keys()):
            sig, o = self.pending[s]
            if sig.time > stamp:
                continue
            assert (
                sig.side == "BUY"
                and s not in a.positions
                and sig.requested == o.requested
            )
            del self.pending[s]
            o.time = stamp
            o.open_price = prices[s]
            px = o.open_price * 1.0005
            n = o.requested
            cap = self.opening_limit(sig, px)
            if cap is not None:
                afford = lots(a.cash, px * 1.0005)
                n = min(cap, afford, n)
                if n < o.requested:
                    o.reason = (
                        ("cash_limited" if n else "insufficient_cash")
                        if afford < cap
                        else "weight_limit"
                    )
            if n == 0:
                o.status = "REJECTED"
                if not o.requested:
                    o.reason = "risk_below_lot"
                continue
            fee = n * px * 0.0005
            o.stop = max(0.0, px - sig.stop_distance)
            a.cash = a.cash - n * px - fee
            if cap is not None:
                assert a.cash >= -1e-6
                a.cash = max(0.0, a.cash)
            a.positions[s] = Position(s, n, stamp, px, fee, o.stop)
            a.marks[s] = px
            o.status, o.fill_price, o.filled, o.commission = "FILLED", px, n, fee


class Budget(Refill):
    def __init__(self, cfg, h, schedule, events, case, mode):
        super().__init__(cfg, h, schedule, events, case, mode)
        self.credit = mode.startswith("U")
        if self.credit or mode in CAPS:
            self.b = Credit(self.market, self.a, mode)

    def eligible_symbol(self, s):
        return self.mode == "freepool" or s in self.pool

    def new_ticket(self, d, sig, order):
        return Ladder(
            d,
            sig.stop_distance / 2,
            POLICY[self.mode][1],
            order.requested,
            sig.equity,
            [(order.fill_price, order.filled)],
        )

    def quote(self, t, px, stop):
        limit = t.unit
        a = self.a
        if self.mode in CAPS:
            held = sum(q for _, q in t.legs)
            limit = min(
                limit, max(0, lots(a.curve[-1]["equity"] * CAPS[self.mode], px) - held)
            )
        if self.mode == "taper":
            limit = floor(t.unit * (4 - len(t.legs)) / 400) * 100
        revised = (
            stop
            if self.mode == "late" and len(t.legs) == 1
            else max(stop, px - 2 * t.n)
        )
        affordable = limit if self.credit else lots(a.cash, px * 1.0005)
        return min(affordable, limit), revised, affordable, limit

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
            elif not self.eligible_symbol(s):
                reason = "left_pool"
            elif s not in bars:
                reason = "no_quote"
            else:
                fill = bars[s].open_price * 1.0005
                if fill < last and self.mode != "O":
                    reason = "price"
                else:
                    qty, eligible, cash_qty, risk_qty = self.quote(t, fill, previous)
                    reason = "filled" if qty else "limit" if not risk_qty else "cash"
            if qty:
                assert pos.shares == pos.entry_shares == sum(q for _, q in t.legs)
                assert qty % 100 == 0 and 0 < qty <= risk_qty
                paid = qty * fill
                fee = paid * 0.0005
                assert self.credit or cash + 1e-6 >= paid + fee
                a.cash = (
                    cash - paid - fee if self.credit else max(0.0, cash - paid - fee)
                )
                pos.entry_price = (pos.entry_price * pos.entry_shares + paid) / (
                    pos.entry_shares + qty
                )
                pos.shares += qty
                pos.entry_shares += qty
                pos.entry_fee += fee
                pos.stop = eligible
                t.legs.append((fill, qty))
                net = t.risk(pos.stop) / t.equity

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
