"""Risk-controlled entry using lagged limits and close-based per-stock reductions."""

from math import fsum, floor
from vnpy_research.portfolio import Position
from studies.cn_cross.strategies.dynamic import DynamicBook, sell_lots, distance
from studies.cn_cross.strategies.front import Leg
from studies.cn_cross.strategies.pursuit import Holding, size
from studies.cn_cross.strategies.adaptive_signal import ceiling
from studies.cn_cross.validation.adaptive_selection import order
from studies.cn_cross.validation.funding import weights


def reductions(trades, marks, sells, nav, lines, budget, active):
    left = {}
    for s, t in trades.items():
        if s in sells:
            continue
        price = marks[s]
        cap = lines[s]
        shares = sum(x.qty for x in t.layers)
        qty = (
            sell_lots(shares - (cap - 0.02) * nav / price, shares)
            if cap and shares * price > cap * nav
            else 0
        )
        left[s] = (shares, qty, distance(t, price, qty))
    reserved = fsum(
        distance(trades[s], marks[s], ignore=hit) for s, (_, hit, _) in sells.items()
    )
    total = fsum(row[2] for row in left.values())
    frac = 0.0
    if active and total > 0 and total + reserved > budget * nav:
        frac = 1 - max(0.0, budget * 0.9 * nav - reserved) / total
    orders = {}
    for s, (shares, qty, r) in left.items():
        extra = sell_lots((shares - qty) * frac, shares - qty) if r > 0 else 0
        if qty + extra:
            orders[s] = (shares, qty, extra)
    return orders


class AdaptiveBook(DynamicBook):
    def line(self, s, i):
        return ceiling(self.p["ceiling"], self.p["mode"], *self.indicators(s, i))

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
        if self.p["gap"] is not None and q:
            allowance = self.prev * (self.line(s, self.i - 1) - self.p["gap"])
            if add:
                allowance -= a.positions[s].shares * self.opens[s][0]
            allowed = floor(max(allowance, 0.0) / px / 100) * 100
            if allowed < q:
                q = allowed
                reason = "aligned"
                self.align_cuts += 1
                self.align_skips += int(q == 0)
        if self.p["budget"] and q:
            limit = (
                floor(
                    max(0.0, self.prev * self.p["budget"] - self.used) / (2 * t.n) / 100
                )
                * 100
            )
            if limit < q:
                self.cuts += 1
                self.skips += int(limit == 0)
                q = limit
                reason = "budget"
            self.used += 2 * t.n * q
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

    def run(self, calendar, indicators):
        self.indicators = indicators
        self.lines = []
        self.align_cuts = self.align_skips = 0
        a = self.account
        v = self.v
        self.cuts = self.skips = self.unfilled = 0
        pending = {}
        prior = ""
        for i, day, d, stamp, quotes in calendar:
            self.i = i
            self.opens = quotes
            pool = self.pool[i]
            self.settle(d, day)
            for s in sorted(self.sells):
                pos = a.positions[s]
                if s in quotes and (not pos.locked_until or d >= pos.locked_until):
                    self.sell(s, day, quotes[s][0] * (1 - self.p["slip"]))
            for s in sorted(pending):
                pos = a.positions[s]
                if s in quotes and (not pos.locked_until or d >= pos.locked_until):
                    self.trim(
                        s, day, prior, quotes[s][0] * (1 - self.p["slip"]), pending[s]
                    )
                else:
                    self.unfilled += 1
            self.used = fsum(
                distance(t, quotes[s][0] if s in quotes else a.marks[s])
                for s, t in self.trades.items()
            )
            offered = rejected = add_orders = add_reject = 0
            for s in order(self.buys, indicators, i, self.p["priority"]):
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
            heat = fsum(distance(t, a.marks[s]) for s, t in self.trades.items()) / nav
            self.daily[-1].update(heat=heat, peak=largest)
            lines = {s: self.line(s, i) for s in self.trades}
            self.lines.append(lines)
            pending = reductions(
                self.trades,
                a.marks,
                self.sells,
                nav,
                lines,
                self.p["budget"],
                self.p["active"],
            )
            for s in pending:
                self.adds.pop(s, None)
            prior = day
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
