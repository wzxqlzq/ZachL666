"""Cash accounts with a fixed campaign budget and true partial exits."""

from dataclasses import dataclass, field
from math import floor, fsum

from vnpy_research.portfolio import Account, Position, Entitlements
from studies.cn_cross.experiments.drawdown import INITIAL
from studies.cn_cross.validation.funding import weights

PARTS = {
    "E": (0.25, 0.25, 0.25, 0.25),
    "T": (0.4, 0.3, 0.2, 0.1),
    "H": (0.5, 0.25, 0.15, 0.1),
    "K": (0.6, 0.2, 0.1, 0.1),
    "B": (0.75, 0.25),
    "S": (1.0,),
}


def policy(mode):
    stop, shape = mode[-2:]
    parts = PARTS[shape]
    prefix = mode[:-2]
    return dict(
        layered=stop == "L",
        anchor=not prefix,
        risks=[
            {"Q": 0.0025, "F": 0.005}[prefix] if prefix else 0.01 * x for x in parts
        ],
        caps=[0.2 * x for x in parts],
    )


PRIMARY = [stop + s for s in "ETHKB" for stop in "UL"] + ["US"]
MODES = PRIMARY + [a + b + c for a in "QF" for c in "EHKB" for b in "UL"]


def apportion(values, number):
    n = sum(values)
    q, rest = zip(*(divmod(number * w, n) for w in values), strict=True)
    result = list(q)
    for idx in sorted(range(len(values)), key=lambda j: -rest[j])[: number - sum(q)]:
        result[idx] += 1
    assert sum(result) == number
    return result


def size(plan, j, n, px, cash, prev, first):
    budget = min(prev, first) if plan["anchor"] else prev
    r = plan["risks"][j]
    w = plan["caps"][j]
    maximum = min(budget * r / (2 * n), budget * w / px)
    if not j:
        maximum = min(maximum, first * r / (2 * n))
    desired = floor(maximum / 100) * 100
    actual = min(desired, floor(cash / (px * 1.0005) / 100) * 100)
    return actual, desired, budget, "risk" if r * px <= w * 2 * n else "fund"


@dataclass
class Leg:
    day: str
    qty: int
    price: float
    stop: float
    net: float


@dataclass
class Trade:
    entry: str
    capital: float
    n: float
    layers: list = field(default_factory=list)
    high: float = 0.0
    trail: float = 0.0
    blocked: bool = False
    reduced: bool = False
    nominal: float = 0.0
    bought: float = 0.0

    def update(self, multiplier, shares, cents):
        self.blocked = True
        self.high = round(self.high * multiplier, 10)
        self.trail = round(self.trail * multiplier, 10)
        existing = [x.qty for x in self.layers]
        for x, extra, cash in zip(
            self.layers,
            apportion(existing, shares),
            apportion(existing, cents),
            strict=True,
        ):
            x.qty += extra
            x.stop = round(x.stop * multiplier, 10)
            x.net += cash / 100

    def trigger(self, high, close, low, moving, layered):
        self.high = max(self.high, high)
        self.trail = max(self.trail, self.high * 0.90)
        all_legs = [j for j, x in enumerate(self.layers) if x.qty]
        hit = [j for j in all_legs if close <= self.layers[j].stop]
        if close <= self.layers[0].stop or (not layered and hit):
            return all_legs, "stop"
        if close <= self.trail if moving else close < low:
            return all_legs, "trail" if moving else "low"
        return hit, "layer"


class Book:
    def __init__(self, h, v, k, mode, pool):
        self.market = h
        self.v = v
        self.moving = k in "BDF"
        self.p = policy(mode)
        self.pool = pool
        self.account = Account(INITIAL)
        self.actions = Entitlements(self.account, h.actions)
        self.trades = {}
        self.buys = {}
        self.sells = {}
        self.adds = {}
        self.daily = []
        self.fills = []
        self.done = []
        self.prev = INITIAL

    def settle(self, d, day):
        a = self.account
        before = {
            e.symbol: (a.positions[e.symbol].shares, a.positions[e.symbol].dividends)
            for e in self.market.actions.get(d, [])
            if e.symbol in self.trades
        }
        self.actions.open(d)
        for e in self.market.actions.get(d, []):
            s = e.symbol
            if s in self.buys:
                sig, capital, n = self.buys[s]
                self.buys[s] = sig, capital, n * e.multiplier
            if s in before:
                assert not e.rights
                pos = a.positions[s]
                qty, div = before[s]
                self.trades[s].update(
                    e.multiplier, pos.shares - qty, round((pos.dividends - div) * 100)
                )
        assert not set(self.market.terminals.get(d, set())).intersection(self.trades)

    def close_trade(self, s, day):
        t = self.trades[s]
        mark = self.account.marks[s]
        profits = [x.net + mark * x.qty for x in t.layers]
        self.done.append(
            dict(
                symbol=s,
                entry=t.entry,
                exit=day,
                layers=len(t.layers),
                reduced=int(t.reduced),
                capital=t.capital,
                nominal=t.nominal / t.capital,
                amount=t.bought / t.capital,
                first=profits[0],
                adds=fsum(profits[1:]),
                net=fsum(profits),
                ret=fsum(profits) / t.capital,
            )
        )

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
            fee = gross * 0.0005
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
        a.cash += sold * px - sold * px * 0.0005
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
            t = Trade(day, cap, n)
        j = len(t.layers)
        q, target, e, reason = size(self.p, j, t.n, px, a.cash, self.prev, t.capital)
        if not q:
            return int(target > 0)
        cost = q * px
        fee = cost * 0.0005
        stop = max(0.0, px - 2 * t.n)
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
        t.nominal += q * 2 * t.n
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
                    self.sell(s, day, quotes[s][0] * 0.9995)
            offered = rejected = add_orders = add_reject = 0
            for s in sorted(self.buys):
                if s not in pool:
                    del self.buys[s]
                elif s in quotes:
                    offered += 1
                    rejected += self.buy(s, stamp, day, quotes[s][0] * 1.0005, False)
            for s in sorted(self.adds):
                t = self.trades[s]
                if not t.blocked and s in pool and s in quotes:
                    px = quotes[s][0] * 1.0005
                    if px >= t.layers[-1].price:
                        add_orders += 1
                        add_reject += self.buy(s, stamp, day, px, True)
            self.adds.clear()
            for s in self.trades:
                if s in quotes:
                    a.marks[s] = quotes[s][2]
            nav = a.equity
            assert nav > 0 and a.cash >= 0 and self.trades.keys() == a.positions.keys()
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
                    and close >= t.layers[-1].price + 0.5 * t.n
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
        assert abs(fsum(x["net"] for x in self.done) - (self.prev - INITIAL)) < 1e-5
        return self
