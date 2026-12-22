"""One add-on under an existing paired A-share book. All quantities are sized before the open."""

from math import ceil, fsum
from types import MethodType


def scale_order(mult, frac):
    return 0.005 * mult * frac


def floor_net(entry, shares, new_price, added, stop, fee=0.0):
    return (stop - entry) * shares + (stop - new_price) * added - fee


def covered_lots(target, lots, net):
    """Largest affordable legal quantity whose modeled sale still covers costs."""
    if net(0) < 0:
        return 0
    lo, hi = 0, target
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if net(lots(mid)) >= 0:
            lo = mid
        else:
            hi = mid - 1
    assert net(lots(lo)) >= 0 and (lo == target or net(lots(lo + 1)) < 0)
    return lots(lo)


def cost_floor(qty, balance, costs):
    """Smallest positive tick that covers the net cost, under today's fees."""

    def paid(cents):
        return balance + qty * cents / 100 - costs(cents / 100)

    lo, hi = 1, max(1, ceil(-balance * 100 / qty))
    while paid(hi) < 0:
        hi *= 2
    while lo < hi:
        mid = (lo + hi) // 2
        if paid(mid) < 0:
            lo = mid + 1
        else:
            hi = mid
    assert paid(lo) >= 0 and (lo == 1 or paid(lo - 1) < 0)
    return lo / 100


def layer_check(self, high, close, low, moving, layered):
    self.high = max(self.high, high)
    self.trail = max(self.trail, self.high * (1 - self.draw))
    live = [j for j, leg in enumerate(self.layers) if leg.qty]
    if close <= self.layers[0].stop:
        return live, "stop"
    if close <= self.trail:
        return live, "trail"
    if len(live) > 1 and close <= self.layers[1].stop:
        return [1], "layer"
    return [], ""


def distribute_sale(legs, qty, price, fees):
    # The add is reduced first. Attribute pro rata fees, even for single-ticket exits.
    remaining = qty
    for leg in reversed(legs):
        sold = min(remaining, leg.qty)
        leg.net += sold * price - fees * (sold / qty)
        leg.qty -= sold
        remaining -= sold
    assert remaining == 0


def make_class(p):
    from cnfreeze.ashare.book import (
        affordable,
        buy_price,
        required,
        base_ticket,
        fill_amount,
        fee,
    )
    from cnfreeze.ashare.rules import buy_lots, split_lots
    from cnfreeze.strategies.front import Leg

    class ProfitBook(p.PoolBook):
        require_target = False

        def __init__(self, m, execution, initial, variant, scenario, start):
            self.mult = initial
            self.kind = variant
            self.scale = 2 / 3 if scenario == "room" else 1.0
            pool = [
                names if day >= start else frozenset()
                for names, day in zip(m.pool, m.v.days, strict=True)
            ]
            self.eligible = m.live if scenario == "wide" else pool
            policy = dict(
                m.policy, initial=100000.0 if scenario == "small" else 10000000.0
            )
            super().__init__(
                m.market, m.v, policy, pool, m.ind, m.terms, execution, schedule={}
            )
            self.p = dict(
                self.p,
                risks=[scale_order(initial, self.scale)],
                caps=[0.30 * self.scale],
            )
            self.sizing = False
            self.probes = []
            self.seen = set()
            self.exit_prices = {}
            self.guard_hits = 0

        def settle(self, d, day):
            # Entitlements adjust marks, stops, dividends and quantities in the frozen book.
            # Rebase the entry price, trigger ATR and original share count for our new test.
            super().settle(d, day)
            for e in self.market.actions.get(d, ()):
                if e.symbol in self.trades:
                    t = self.trades[e.symbol]
                    assert not e.rights
                    t.n *= e.multiplier
                    t.base_price = round(t.base_price * e.multiplier, 10)
                    t.base_count += int(t.base_count * (e.bonus + e.transfer))

        def line(self, s, i):
            cap = super().line(s, i)
            if self.sizing and self.scale < 1:
                return (cap - self.p["gap"]) * self.scale + self.p["gap"]
            return cap

        def initial_orders(self, day, marks):
            # Parent sizer uses 2 x its risk unit. Preserve the original N on all tickets.
            before = self.buys.copy()
            if self.mult == 1:
                self.buys = {s: (sig, e, n * 0.5) for s, (sig, e, n) in before.items()}
            self.sizing = True
            try:
                buys, used = super().buys_before_open(day, marks)
            finally:
                self.sizing = False
            if self.mult == 1:
                self.buys = {s: before[s] for s in self.buys}
                for x in buys:
                    x["atr"] *= 2
            return buys, used

        def buys_before_open(self, day, marks, quotes=None):
            assert quotes is None
            orders, used = self.initial_orders(day, marks)
            if self.kind == "plain":
                return orders, used
            cash = self.account.cash - fsum(x["reserved"] for x in orders)
            heat = self.prev * self.p["budget"] - used - fsum(x["risk"] for x in orders)
            prev = self.i - 1
            for s, t in sorted(self.trades.items()):
                if (s, t.entry) in self.seen or s in self.sells or s in self.pending:
                    continue
                if s not in self.eligible[prev] or s not in self.eligible[self.i]:
                    continue
                if self.v.px[s][prev, 4] <= 0 or marks[s] < t.base_price + 2 * t.n:
                    continue
                self.seen.add((s, t.entry))
                a = self.terms.get(s, self.i)
                held = self.account.positions[s].shares
                stop = max(t.layers[0].stop, t.trail)
                desired = buy_lots(s, t.base_count * 0.5)
                bid = buy_price(a, self.exec.guard) if a and not a.st else 0.0
                headroom = self.line(s, prev) * self.prev
                cap = buy_lots(s, headroom / bid - held) if bid else 0
                span = (
                    max(0.0, bid - stop)
                    if self.kind in ("raw", "covered", "cost")
                    else 0.5 * t.n
                )
                risk_cap = buy_lots(s, max(0.0, heat) / span) if span else desired
                target = min(desired, cap, risk_cap)
                q = (
                    affordable(s, day, target, max(0.0, cash), bid, self.exec.slip)
                    if target
                    else 0
                )
                available = q
                if self.require_target and q < desired:
                    q = 0
                if self.kind == "covered" and q:
                    assert bid > stop

                    def test_floor(n, s=s, t=t, stop=stop, held=held, bid=bid):
                        buy = required(s, day, n, bid, self.exec.slip) if n else 0.0
                        sell = fsum(
                            fee(s, day, "SELL", held + n, stop, self.exec.slip).values()
                        )
                        return t.layers[0].net + (held + n) * stop - buy - sell

                    q = covered_lots(q, lambda n, s=s: buy_lots(s, n), test_floor)
                reserve = required(s, day, q, bid, self.exec.slip) if q else 0.0
                if not bid:
                    reason = "status"
                elif not desired:
                    reason = "lot"
                elif not cap:
                    reason = "cap"
                elif not risk_cap:
                    reason = "budget"
                elif self.require_target and available and not q:
                    reason = "under_target"
                elif available and not q:
                    reason = "uncovered"
                elif not q:
                    reason = "cash"
                else:
                    reason = "planned"
                detail = dict(
                    symbol=s,
                    entry=t.entry,
                    signal=self.v.days[prev],
                    day=day,
                    equity=self.prev,
                    n=t.n,
                    base=t.base_price,
                    mark=marks[s],
                    prior_stop=stop,
                    held=held,
                    initial_qty=t.base_count,
                    wanted=desired,
                    cap=cap,
                    heat_limit=risk_cap,
                    cash=max(0.0, cash),
                    bid=bid,
                    submitted=q,
                    status=reason,
                    possible=0,
                    added=0,
                    open=0.0,
                    after_stop=0.0,
                    ideal=0.0,
                    risk_before=held * max(0, marks[s] - stop),
                    risk_after=0.0,
                    floating_pnl=t.layers[0].net + held * marks[s],
                )
                self.probes.append(detail)
                if not q:
                    continue
                assert (held + q) * bid <= headroom + 1e-5
                assert reserve <= cash + 1e-5 and span * q <= heat + 1e-5
                cash -= reserve
                heat -= q * span
                x = base_ticket(s, day, "BUY", detail["signal"], "add", a, q, bid)
                x.update(
                    atr=t.n,
                    target=desired,
                    risk=q * span,
                    reserved=reserve,
                    probe=len(self.probes) - 1,
                )
                if self.kind == "lock":
                    # No funds are encumbered by a counterfactual after this batch.
                    x.update(risk=0.0, reserved=0.0)
                orders.append(x)
            return orders, used

        def sells_before_open(self, day):
            # Escalate an unfilled layer exit if the base has also breached.
            for s, (_sig, _hits, reason) in list(self.sells.items()):
                if reason != "layer":
                    continue
                t = self.trades[s]
                if self.account.marks[s] <= max(t.trail, t.layers[0].stop):
                    self.sells[s] = (self.v.days[self.i - 1], [0, 1], "stop")
            sales = super().sells_before_open(day)
            for x in sales:
                if x["reason"] == "layer" and x["submitted"]:
                    s = x["symbol"]
                    wanted = self.trades[s].layers[1].qty
                    held = self.account.positions[s].shares
                    q = min(
                        held,
                        max(200, wanted)
                        if s.startswith("688")
                        else ceil(wanted / 100) * 100,
                    )
                    if q < held and held - q < 100:
                        q = held
                    x.update(
                        submitted=q,
                        target=q,
                        children=len(split_lots(s, "SELL", q, day)),
                    )
            return sales

        def execute(self, x, d, stamp, quotes):
            a = self.account
            s = x["symbol"]
            side = x["side"]
            day = x["day"]
            if side == "BUY" and x["reason"] != "add":
                super().execute(x, d, stamp, quotes)
                if x["qty"]:
                    t = self.trades[s]
                    t.base_price = x["price"]
                    t.base_count = x["qty"]
                    if self.mult == 1:
                        t.layers[0].stop = a.positions[s].stop = max(
                            0.0, x["price"] - t.n
                        )
                        t.nominal = x["qty"] * t.n
                return
            t = self.trades[s]
            if side == "SELL" and len(t.layers) == 1:
                return super().execute(x, d, stamp, quotes)
            pos = a.positions[s]
            assert t.entry < day and x["signal"] < day
            ainfo = self.terms.get(s, self.i)
            op = quotes[s][0] if s in quotes else 0.0
            if not ainfo:
                q, status = 0, "no_reference"
            else:
                locked = bool(
                    side == "SELL" and pos.locked_until and pos.locked_until > d
                )
                q, status = fill_amount(
                    s,
                    side,
                    x["submitted"],
                    pos.shares,
                    ainfo,
                    op,
                    x["limit"],
                    self.exec.share,
                    locked,
                )
            px = op if q else 0.0
            charges = fee(s, day, side, q, px, self.exec.slip)
            costs = fsum(charges.values())
            gross = q * px
            x.update(qty=q, price=px, status=status, amount=gross, open=op, **charges)
            if side == "BUY":
                z = self.probes[x["probe"]]
                z.update(status=status, possible=q, open=op)
                if self.kind != "lock":
                    self.orders.append(x)
                if not q:
                    return
                assert (
                    len(t.layers) == 1
                    and t.layers[0].qty == pos.shares
                    and q <= x["submitted"]
                )
                new_stop = max(0.0, px - 0.5 * t.n)
                if self.kind == "cost":

                    def expected(level):
                        return fsum(
                            fee(
                                s, day, "SELL", pos.shares + q, level, self.exec.slip
                            ).values()
                        )

                    new_stop = cost_floor(
                        pos.shares + q, t.layers[0].net - gross - costs, expected
                    )
                if self.kind in ("lock", "both", "cost"):
                    t.layers[0].stop = pos.stop = max(t.layers[0].stop, new_stop)
                if self.kind != "lock":
                    assert gross + costs <= x["reserved"] + 1e-5
                    pos.shares += q
                    a.cash -= gross + costs
                    t.bought += gross + costs
                    t.nominal += q * x["atr"] * 0.5
                    floor = t.layers[0].stop if self.kind != "layer" else new_stop
                    t.layers.append(Leg(day, q, px, floor, -gross - costs))
                    if self.kind == "layer":
                        t.trigger = MethodType(layer_check, t)
                    z["added"] = q
                # A deliberately idealized sale at the current stops. Excludes any future gap.
                exits = {}
                for leg in t.layers:
                    level = max(leg.stop, t.trail)
                    exits[level] = exits.get(level, 0) + leg.qty
                ideal = fsum(y.net for y in t.layers)
                for level, n in exits.items():
                    ideal += level * n - fsum(
                        fee(s, day, "SELL", n, level, self.exec.slip).values()
                    )
                if self.kind in ("covered", "cost"):
                    assert ideal >= -1e-5
                z.update(
                    ideal=ideal,
                    after_stop=max(t.layers[-1].stop, t.trail),
                    risk_after=sum(
                        n * max(0.0, px - level) for level, n in exits.items()
                    ),
                )
                self.guard_hits += 1
            else:
                self.orders.append(x)
                if not q:
                    return
                assert t.layers[-1].day < day
                a.cash += gross - costs
                pos.shares -= q
                distribute_sale(t.layers, q, px, costs)
                assert pos.shares == sum(y.qty for y in t.layers) >= 0
                if not pos.shares:
                    self.exit_prices[s, t.entry] = (px, x["reason"])
                    self.close_trade(s, day)
                    self.sells.pop(s, None)
                    del a.positions[s], self.trades[s]
                else:
                    t.reduced = True
                    if x["reason"] == "layer" and not t.layers[1].qty:
                        self.sells.pop(s, None)
            assert a.cash >= -1e-5

    return ProfitBook
