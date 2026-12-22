"""Pre-open order construction and a conservative auction simulation for Shanghai/Shenzhen."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from math import fsum, floor
from functools import lru_cache
import numpy as np
from studies.cn_cross.ashare.rules import (
    buy_lots,
    sell_lots,
    split_lots,
    costs,
    limit_prices,
)
from studies.cn_cross.strategies.adaptive import AdaptiveBook, reductions
from studies.cn_cross.strategies.pursuit import Holding
from studies.cn_cross.strategies.dynamic import distance
from studies.cn_cross.strategies.front import Leg
from vnpy_research.portfolio import Position


@dataclass(frozen=True)
class Execution:
    guard: int | None = None
    share: float = 0
    slip: float = 0.0005
    hindsight: bool = False


CASES = {
    "known_open": Execution(hindsight=True),
    "auction": Execution(),
    "guard02": Execution(guard=2),
    "guard05": Execution(guard=5),
    "capacity01": Execution(share=0.01),
    "capacity03": Execution(share=0.03),
    "slip10": Execution(slip=0.001),
}


@dataclass(frozen=True)
class Terms:
    ref: float
    lower: float
    upper: float
    st: bool
    median: float


class CalendarTerms:
    """Reference prices from the raw exchange preclose field, never from today's open."""

    def __init__(self, v, reference):
        self.v = v
        self.reference = reference
        self.get = lru_cache(None)(self._get)

    def _get(self, s, i):
        prev, st = self.reference[s][i]
        if prev <= 0 or not np.isfinite(prev):
            return None
        lo, hi = limit_prices(s, self.v.days[i], float(prev), int(st))
        past = self.v.px[s][:i, 4]
        hist = past[past > 0][-20:]
        if len(hist) < 20:
            raise ValueError(f"not enough volume history {s}")
        return Terms(float(prev), lo, hi, bool(st), float(np.median(hist)))


def fee(s, day, side, n, px, slip):
    parts = split_lots(s, side, n, day)
    charges = [costs(s, day, side, q, px) for q in parts]
    ans = {
        key: round(fsum(x[key] for x in charges), 2)
        for key in ("commission", "stamp", "transfer")
    }
    ans.update(slippage=round(px * n * slip, 6))
    return ans


def required(s, day, n, px, slip):
    return px * n + fsum(fee(s, day, "BUY", n, px, slip).values())


def affordable(s, day, target, cash, px, slip):
    # Fees are nonlinear at the commission minimum and on splits.
    proposed = buy_lots(s, min(target, cash / (px * (1 + slip + 0.0005))))
    if not proposed or required(s, day, proposed, px, slip) <= cash:
        return proposed
    low, high = 0, proposed
    while low < high:
        mid = (low + high + 1) // 2
        n = buy_lots(s, mid)
        if required(s, day, n, px, slip) <= cash:
            low = mid
        else:
            high = mid - 1
    return buy_lots(s, low)


def buy_price(info, guard):
    if guard is None:
        return info.upper
    val = (Decimal(str(info.ref)) * (100 + guard) / 100).quantize(
        Decimal(".01"), rounding=ROUND_DOWN
    )
    return min(info.upper, float(val))


def fill_amount(s, side, wanted, held, info, op, limit, share, locked=False):
    if locked:
        return 0, "locked"
    if not wanted:
        return 0, "no_size"
    if not op:
        return 0, "no_quote"
    if not info.lower <= op <= info.upper:
        raise ValueError(f"outside ordinary daily price band {s} {op} {info}")
    if side == "BUY" and op >= info.upper:
        return 0, "up_limit"
    if side == "SELL" and op <= info.lower:
        return 0, "down_limit"
    if side == "BUY" and op > limit:
        return 0, "above_bid"
    if side == "SELL" and op < limit:
        return 0, "below_ask"
    cap = min(wanted, floor(share * info.median)) if share else wanted
    n = buy_lots(s, cap) if side == "BUY" else sell_lots(s, cap, held)
    return n, ("filled" if n == wanted else "partial" if n else "capacity")


def base_ticket(s, day, side, sig, kind, info, n, limit):
    return dict(
        day=day,
        symbol=s,
        side=side,
        signal=sig,
        reason=kind,
        ref=info.ref if info else 0,
        lower=info.lower if info else 0,
        upper=info.upper if info else 0,
        median20=info.median if info else 0,
        limit=limit,
        submitted=n,
        children=len(split_lots(s, side, n, day)),
        reserved=0.0,
        risk=0.0,
        atr=0.0,
        target=n,
    )


class AShareBook(AdaptiveBook):
    """Single-entry portfolios only. No installation into the shared engine."""

    def __init__(self, h, v, p, pool, indicators, terms, execution):
        super().__init__(h, v, p, pool)
        if (
            len(p["caps"]) != 1
            or p["stops"] != [2.0]
            or p["risks"] != [0.01]
            or not p["trail"]
        ):
            raise ValueError("expected the frozen single-entry CN policy")
        self.indicators = indicators
        self.terms = terms
        self.exec = execution
        self.orders = []
        self.pending = {}
        self.pending_day = ""

    def sells_before_open(self, day):
        result = []
        for s in [*sorted(self.sells), *sorted(self.pending)]:
            info = self.terms.get(s, self.i)
            held = self.account.positions[s].shares
            if s in self.sells:
                sig, _, kind = self.sells[s]
                n = held
            else:
                old, cap, extra = self.pending[s]
                sig = self.pending_day
                kind = (
                    "reduce_both"
                    if cap and extra
                    else "reduce_cap"
                    if cap
                    else "reduce_budget"
                )
                desired = (cap + extra) * held / old
                if s.startswith("688"):
                    n = min(held, max(200, int(np.ceil(desired))))
                else:
                    n = min(held, int(np.ceil(desired / 100)) * 100)
                    if held - n < 100:
                        n = held
            if not info:
                n = 0
            ticket = base_ticket(
                s, day, "SELL", sig, kind, info, n, info.lower if info else 0
            )
            result.append(ticket)
        return result

    def buys_before_open(self, day, marks, quotes=None):
        # The diagnostic variant alone is allowed to observe the open in sizing.
        if (quotes is not None) != self.exec.hindsight:
            raise ValueError("unexpected quote access")
        cash = self.account.cash
        used = fsum(distance(t, marks[s]) for s, t in self.trades.items())
        heat = max(0.0, self.prev * self.p["budget"] - used)
        result = []
        for s in sorted(list(self.buys)):
            if s not in self.pool[self.i]:
                del self.buys[s]
                continue
            sig, initial, n = self.buys[s]
            info = self.terms.get(s, self.i)
            if not info or info.st:
                result.append(
                    base_ticket(
                        s,
                        day,
                        "BUY",
                        sig,
                        "no_reference" if not info else "risk_warning",
                        info,
                        0,
                        0,
                    )
                )
                continue
            limit = buy_price(info, self.exec.guard)
            calc = quotes[s][0] if quotes is not None and s in quotes else limit
            base = min(initial, self.prev)
            funds = base * self.p["caps"][0]
            if self.p["gap"] is not None:
                funds = min(
                    funds, self.prev * (self.line(s, self.i - 1) - self.p["gap"])
                )
            target = buy_lots(s, min(funds / calc, base * 0.01 / (2 * n)))
            nmax = target
            if self.p["budget"]:
                nmax = min(nmax, buy_lots(s, heat / (2 * n)))
            q = affordable(s, day, nmax, cash, calc, self.exec.slip)
            reserve = required(s, day, q, calc, self.exec.slip)
            if not self.exec.hindsight:
                assert calc == limit
            assert reserve <= cash + 1e-6 and q <= nmax
            kind = "cash" if q < nmax else "budget" if nmax < target else "entry"
            ticket = base_ticket(s, day, "BUY", sig, kind, info, q, limit)
            ticket.update(atr=n, reserved=reserve, risk=2 * n * q, target=target)
            result.append(ticket)
            cash -= reserve
            heat = max(0.0, heat - ticket["risk"])
        return result, used

    def execute(self, x, d, stamp, quotes):
        a = self.account
        s = x["symbol"]
        day = x["day"]
        buy = x["side"] == "BUY"
        pos = a.positions.get(s)
        assert (not pos) == buy and x["signal"] < day
        held = pos.shares if pos else 0
        op = quotes[s][0] if s in quotes else 0.0
        info = self.terms.get(s, self.i)
        if not info or (buy and info.st):
            q, status = 0, x["reason"] if buy else "no_reference"
        else:
            locked = pos and (
                self.trades[s].entry == day
                or (pos.locked_until and pos.locked_until > d)
            )
            q, status = fill_amount(
                s,
                x["side"],
                x["submitted"],
                held,
                info,
                op,
                x["limit"],
                self.exec.share,
                locked,
            )
        px = op if q else 0.0
        charges = fee(s, day, x["side"], q, px, self.exec.slip)
        amount = px * q
        fee_total = fsum(charges.values())
        x.update(qty=q, price=px, status=status, amount=amount, open=op, **charges)
        self.orders.append(x)
        if buy:
            # No quote: retain only while eligibility continues. A priced but
            # unfilled order expires; today's close may independently re-trigger.
            if op:
                self.buys.pop(s)
            if not q:
                return
            assert amount + fee_total <= x["reserved"] + 1e-5
            n = x["atr"]
            stop = max(0.0, px - 2 * n)
            a.cash -= amount + fee_total
            a.positions[s] = Position(s, q, stamp, px, fee_total, stop)
            t = Holding(day, self.prev, n, draw=self.p["trail"])
            t.layers.append(Leg(day, q, px, stop, -amount - fee_total))
            t.bought = amount
            t.nominal = 2 * q * n
            self.trades[s] = t
        elif q:
            t = self.trades[s]
            leg = t.layers[0]
            a.cash += amount - fee_total
            leg.net += amount - fee_total
            leg.qty -= q
            pos.shares -= q
            assert leg.qty == pos.shares >= 0
            if not pos.shares:
                self.close_trade(s, day)
                self.sells.pop(s, None)
                del a.positions[s], self.trades[s]
            else:
                t.reduced = True
        assert a.cash >= -1e-5

    def run(self, calendar):
        a = self.account
        v = self.v
        for i, day, d, stamp, quotes in calendar:
            self.i = i
            self.settle(d, day)
            free = a.cash
            sales = self.sells_before_open(day)
            if not self.exec.hindsight:
                buys, used = self.buys_before_open(day, a.marks)
            for ticket in sales:
                self.execute(ticket, d, stamp, quotes)
            if self.exec.hindsight:
                free = a.cash
                marks = {
                    s: (quotes[s][0] if s in quotes else a.marks[s])
                    for s in self.trades
                }
                buys, used = self.buys_before_open(day, marks, quotes)
            reserved = fsum(x["reserved"] for x in buys)
            risk = fsum(x["risk"] for x in buys)
            assert reserved <= free + 1e-5
            if self.p["budget"]:
                assert risk <= max(0.0, self.prev * self.p["budget"] - used) + 1e-5
            for ticket in buys:
                self.execute(ticket, d, stamp, quotes)
            for s, t in self.trades.items():
                if s not in quotes:
                    continue
                _, high, close = quotes[s]
                a.marks[s] = close
                if s not in self.sells:
                    hits, reason = t.trigger(high, close, None, True, False)
                    if hits:
                        self.sells[s] = day, hits, reason
            nav = a.equity
            assert nav > 0 and self.trades.keys() == a.positions.keys()
            self.daily.append(
                dict(
                    day=day,
                    nav=nav,
                    cash=a.cash,
                    mv=a.market_value,
                    receivable=a.receivable,
                    holdings={s: p.shares for s, p in a.positions.items()},
                    free=free,
                    reserved=reserved,
                    used_risk=used,
                    request_risk=risk,
                    pending_exits=len(self.sells),
                )
            )
            lines = {s: self.line(s, i) for s in self.trades}
            self.pending = reductions(
                self.trades,
                a.marks,
                self.sells,
                nav,
                lines,
                self.p["budget"],
                self.p["active"],
            )
            self.pending_day = day
            for s in self.pool[i]:
                if (
                    s in quotes
                    and s not in self.buys
                    and s not in self.trades
                    and v.ready[s][i]
                ):
                    high, _, n = v.levels(s, i)
                    if quotes[s][2] > high and n > 0:
                        self.buys[s] = day, nav, n
            self.actions.close(d)
            self.prev = nav
        for s in self.trades:
            self.close_trade(s, "")
        assert (
            abs(fsum(t["net"] for t in self.done) - (self.prev - self.p["initial"]))
            < 1e-5
        )
        return self
