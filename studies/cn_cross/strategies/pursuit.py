"""Capped two-layer and original single-entry books with independent cash balances."""

from math import floor, fsum
from dataclasses import dataclass
from studies.cn_cross.validation.funding import weights
from vnpy_research.portfolio import Account, Position, Entitlements
from studies.cn_cross.strategies.front import Book, Trade, Leg
from studies.cn_cross.experiments.drawdown import INITIAL


@dataclass
class Holding(Trade):
    draw: float = 0.10

    def trigger(self, high, close, low, moving, layered):
        self.high = max(self.high, high)
        self.trail = max(self.trail, self.high * (1 - self.draw))
        all_legs = [j for j, x in enumerate(self.layers) if x.qty]
        hit = [j for j in all_legs if close <= self.layers[j].stop]
        if close <= self.layers[0].stop or (not layered and hit):
            return all_legs, "stop"
        if close <= self.trail if moving else close < low:
            return all_legs, "trail" if moving else "low"
        return hit, "layer"


def size(p, j, n, px, cash, prev, first):
    e = first if p["legacy"] else min(prev, first)
    span = p["stops"][j] * n
    risk = e * p["risks"][j] / span
    cap = float("inf") if p["legacy"] else e * p["caps"][j] / px
    desired = floor(min(risk, cap) / 100) * 100
    q = min(desired, floor(cash / (px * (1 + p["fee"])) / 100) * 100)
    return q, desired, e, "risk" if risk <= cap else "fund"


class AccountBook(Book):
    def __init__(self, h, v, policy, pool):
        self.market = h
        self.v = v
        self.p = policy
        self.moving = bool(policy["trail"])
        self.pool = pool
        self.prev = policy["initial"]
        self.account = Account(self.prev)
        self.actions = Entitlements(self.account, h.actions)
        self.buys, self.adds, self.sells, self.trades = {}, {}, {}, {}
        self.daily, self.fills, self.done, self.marked = [], [], [], []

    def sell(self, s, day, px):
        a = self.account
        t = self.trades[s]
        pos = a.positions[s]
        sig, hits, reason = self.sells.pop(s)
        sold = 0
        for j in hits:
            x = t.layers[j]
            assert x.day < day and x.qty > 0
            gross = x.qty * px
            fee = gross * self.p["fee"]
            self.fills.append(
                dict(
                    day=day,
                    symbol=s,
                    side="SELL",
                    entry=t.entry,
                    signal=sig,
                    layer=j + 1,
                    qty=x.qty,
                    price=px,
                    fee=fee,
                    atr=t.n,
                    stop=x.stop,
                    reason=reason,
                    capital=t.capital,
                    requested=x.qty,
                )
            )
            x.net += gross - fee
            sold += x.qty
            x.qty = 0
        a.cash += sold * px - sold * px * self.p["fee"]
        pos.shares -= sold
        assert pos.shares == sum(x.qty for x in t.layers)
        if not pos.shares:
            self.close_trade(s, day)
            del self.trades[s], a.positions[s]
        else:
            assert self.p["layered"] and t.layers[0].qty
            t.blocked = True
            t.reduced = True

    def buy(self, s, stamp, day, px, add):
        a = self.account
        if add:
            sig = self.adds[s]
            t = self.trades[s]
            assert not t.blocked and t.layers[-1].price <= px
        else:
            sig, cap, n = self.buys.pop(s)
            t = Holding(day, cap, n, draw=self.p["trail"])
        j = len(t.layers)
        q, target, e, reason = size(self.p, j, t.n, px, a.cash, self.prev, t.capital)
        if not q:
            return int(target > 0)
        cost = q * px
        fee = cost * self.p["fee"]
        stop = max(0.0, px - self.p["stops"][j] * t.n)
        a.cash = a.cash - cost - fee
        assert a.cash >= -1e-6
        a.cash = max(0.0, a.cash)
        if not add:
            a.positions[s] = Position(s, q, stamp, px, fee, stop)
            self.trades[s] = t
        else:
            a.positions[s].shares += q
        t.layers.append(Leg(day, q, px, stop, -cost - fee))
        t.bought += cost
        t.nominal += q * self.p["stops"][j] * t.n
        self.fills.append(
            dict(
                day=day,
                symbol=s,
                side="BUY",
                entry=t.entry,
                signal=sig,
                layer=j + 1,
                qty=q,
                price=px,
                fee=fee,
                atr=t.n,
                stop=stop,
                reason=reason,
                capital=e,
                requested=target,
            )
        )
        return 0

    def run(self, calendar):
        a = self.account
        v = self.v
        for i, day, d, stamp, quotes in calendar:
            pool = self.pool[i]
            self.settle(d, day)
            for s in sorted(self.sells):
                pos = a.positions[s]
                if s in quotes and (not pos.locked_until or d >= pos.locked_until):
                    self.sell(s, day, quotes[s][0] * (1 - self.p["slip"]))
            offered = rejected = add_orders = add_reject = 0
            for s in sorted(self.buys):
                if s not in pool:
                    del self.buys[s]
                elif s in quotes:
                    offered += 1
                    rejected += self.buy(
                        s, stamp, day, quotes[s][0] * (1 + self.p["slip"]), False
                    )
            for s in sorted(self.adds):
                t = self.trades[s]
                if not t.blocked and s in pool and s in quotes:
                    px = quotes[s][0] * (1 + self.p["slip"])
                    if px >= t.layers[-1].price:
                        add_orders += 1
                        add_reject += self.buy(s, stamp, day, px, True)
            self.adds.clear()
            for s in self.trades:
                if s in quotes:
                    a.marks[s] = quotes[s][2]
            nav = a.equity
            assert nav > 0 and a.cash >= 0 and self.trades.keys() == a.positions.keys()
            self.marked.append(
                {s: pos.shares * a.marks[s] for s, pos in a.positions.items()}
            )
            amounts = [pos.shares * a.marks[s] for s, pos in a.positions.items()]
            count, gross, largest, _, weight, weight3, effective, _ = weights(
                amounts, nav
            )
            self.daily.append(
                dict(
                    day=day,
                    nav=nav,
                    cash=a.cash,
                    mv=a.market_value,
                    receivable=a.receivable,
                    names=int(count),
                    gross=gross,
                    largest=largest,
                    weight=weight,
                    weight3=weight3,
                    effective=effective,
                    offered=offered,
                    rejected=rejected,
                    add_orders=add_orders,
                    add_reject=add_reject,
                )
            )
            for s, t in self.trades.items():
                if s in self.sells or s not in quotes:
                    continue
                _, high, close = quotes[s]
                low = v.levels(s, i)[1] if not self.moving else None
                hits, reason = t.trigger(
                    high, close, low, self.moving, self.p["layered"]
                )
                if hits:
                    self.sells[s] = day, hits, reason
                elif (
                    s in pool
                    and not t.blocked
                    and len(t.layers) < len(self.p["caps"])
                    and close >= t.layers[-1].price + self.p["step"] * t.n
                ):
                    self.adds[s] = day
            for s in pool:
                if (
                    s in quotes
                    and s not in self.buys
                    and s not in self.trades
                    and v.ready[s][i]
                ):
                    high, _, atr = v.levels(s, i)
                    if quotes[s][2] > high and atr > 0:
                        self.buys[s] = day, nav, atr
            self.actions.close(d)
            self.prev = nav
        for s in self.trades:
            self.close_trade(s, "")
        assert (
            abs(fsum(x["net"] for x in self.done) - (self.prev - self.p["initial"]))
            < 1e-5
        )
        return self


def policy(
    c1=0.18,
    r1=0.0075,
    c2=0.0,
    r2=0.0,
    step=0.5,
    layered=True,
    k1=2.0,
    k2=2.0,
    trail=0.10,
    legacy=False,
):
    assert (c2 > 0) == (r2 > 0)
    return dict(
        caps=[c1, c2] if c2 else [c1],
        risks=[r1, r2] if c2 else [r1],
        stops=[k1, k2] if c2 else [k1],
        step=step,
        trail=trail,
        legacy=legacy,
        initial=INITIAL,
        fee=0.0005,
        slip=0.0005,
        anchor=True,
        layered=bool(layered and c2),
    )


def designs():
    one = dict(FS=policy(0, 0.01, legacy=True), N=policy(), N9=policy(0.18, 0.009))
    for name, r, c, a, layered in [
        ("F", 0.0075, 0.02, 0.001, True),
        ("L", 0.0075, 0.05, 0.0025, True),
        ("U", 0.009, 0.02, 0.001, False),
    ]:
        for s in (0.5, 1.0, 1.5, 2.0):
            one[f"{name}{int(s * 10):02d}"] = policy(0.18, r, c, a, s, layered)
    for c in (18, 20, 22, 25):
        for r in (60, 75, 90, 100):
            if c == 18 and r in (75, 90):
                continue
            one[f"C{c}R{r}"] = policy(c / 100, r / 10000)
    for c in (20, 22, 25):
        for r in (60, 75, 90):
            one[f"J{c}R{r}"] = policy(c / 100, r / 10000, 0.02, 0.001, 1)
    for m in ("FS", "N", "F10", "U10"):
        for t in (0.0, 0.08, 0.12, 0.15):
            one[f"{m}T{round(100 * t):02d}"] = dict(one[m], trail=t)
    for i in (1.5, 2.0, 2.5):
        for j in (1.5, 2.0, 2.5):
            if i == j == 2.0:
                continue
            one[f"K{int(i * 10)}{int(j * 10)}"] = policy(
                0.18, 0.0075, 0.02, 0.001, 1, k1=i, k2=j
            )
    return one


PLANS = designs()


def portfolios():
    full = {f"{k}_{m}": [(k, m)] for k in "BDF" for m in PLANS}
    for combo in ("BD", "BF", "DF", "BDF"):
        for m in ("FS", "N", "F05", "F15", "U05", "C22R90", "FST08", "FST12"):
            full[f"{combo}_{m}"] = [(k, m) for k in combo]
    for pair in ("BD", "BF", "DB", "DF", "FB", "FD"):
        for m in ("F15", "U05", "FST08", "FST12"):
            full[f"{pair}_FS+{m}"] = [(pair[0], "FS"), (pair[1], m)]
    return full
