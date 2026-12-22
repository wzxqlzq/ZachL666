"""Apply historical step and exit policies to the pre-open pair."""

from types import MethodType
from math import fsum, ceil


def designs():
    from cnfreeze.strategies.pursuit import PLANS, policy

    cases = {k: PLANS[k] for k in ("FS", "FST00", "FST12", "N", "NT00", "NT12")}
    cases["F20T12"] = dict(PLANS["F20"], trail=0.12)
    cases.update(
        {
            f"{tag}{i:02d}": PLANS[f"{tag}{i:02d}"]
            for tag in "FLU"
            for i in (5, 10, 15, 20)
        }
    )
    for label, cap, risk in (
        ("pyramid", 1.0, 0.005),
        ("dual", 0.05, 0.005),
        ("dual25", 0.05, 0.0025),
    ):
        cases[label] = dict(
            policy(), caps=[cap] * 4, risks=[risk] * 4, stops=[2.0] * 4, layered=False
        )
    return {
        f"step_{pool}_{label}": dict(pool="CSI_" + pool, steps=policy)
        for pool in ("ref", "D", "F", "n8")
        for label, policy in cases.items()
    }


def create(m, spec, x):
    from cnfreeze.ashare.book import (
        base_ticket,
        affordable,
        buy_price,
        required,
        fee,
        fill_amount,
    )
    from cnfreeze.ashare.rules import buy_lots, split_lots
    from cnfreeze.strategies.front import Leg
    from cnfreeze.atr.profit import distribute_sale

    cfg = spec["steps"]
    pool = m.pools[spec["pool"]]
    pol = dict(
        cfg,
        mode="F",
        gap=None,
        ceiling=0.0,
        budget=0.0,
        active=False,
        priority="code",
        risks=[0.01],
        caps=[cfg["caps"][0]],
        stops=[2.0],
        trail=cfg["trail"] or 0.12,
    )

    class Step(m.Single):
        def settle(self, d, day):
            super().settle(d, day)
            for e in self.market.actions.get(d, ()):
                if e.symbol in self.trades:
                    t = self.trades[e.symbol]
                    t.n *= e.multiplier

        def buys_before_open(self, day, marks, quotes=None):
            orders, used = super().buys_before_open(day, marks, quotes)
            cash = self.account.cash - fsum(z["reserved"] for z in orders)
            for s, t in sorted(self.trades.items()):
                i = self.i - 1
                k = len(t.layers)
                if (
                    k == len(cfg["caps"])
                    or s in self.sells
                    or s in self.frozen
                    or t.blocked
                    or s not in pool[i]
                    or s not in pool[i + 1]
                    or not self.v.px[s][i, 4]
                    or marks[s] < t.layers[-1].price + cfg["step"] * t.n
                ):
                    continue
                info = self.terms.get(s, self.i)
                if not info or info.st:
                    continue
                bid = buy_price(info, self.exec.guard)
                cap = min(t.capital, self.prev)
                target = buy_lots(
                    s,
                    min(
                        cap * cfg["risks"][k] / (cfg["stops"][k] * t.n),
                        cap * cfg["caps"][k] / bid,
                    ),
                )
                q = affordable(s, day, target, max(0.0, cash), bid, self.exec.slip)
                if not q:
                    continue
                reserve = required(s, day, q, bid, self.exec.slip)
                assert reserve <= cash + 1e-5
                cash -= reserve
                ticket = base_ticket(s, day, "BUY", self.v.days[i], "add", info, q, bid)
                ticket.update(
                    atr=t.n,
                    risk=q * t.n * cfg["stops"][k],
                    target=target,
                    reserved=reserve,
                )
                orders.append(ticket)
            return orders, used

        def sells_before_open(self, day):
            for s, (_sig, _hits, why) in list(self.sells.items()):
                if why == "layer":
                    h = self.trades[s]
                    if self.account.marks[s] <= max(h.layers[0].stop, h.trail):
                        self.sells[s] = (self.v.days[self.i - 1], [0, 1], "stop")
            orders = super().sells_before_open(day)
            for ticket in orders:
                if ticket["reason"] != "layer" or not ticket["submitted"]:
                    continue
                s = ticket["symbol"]
                t = self.trades[s]
                assert len(t.layers) == 2
                held = self.account.positions[s].shares
                target = t.layers[-1].qty
                n = min(
                    held,
                    max(200, target)
                    if s.startswith("688")
                    else ceil(target / 100) * 100,
                )
                if held - n < 100:
                    n = held
                ticket.update(
                    submitted=n, target=n, children=len(split_lots(s, "SELL", n, day))
                )
            return orders

        def execute(self, ticket, d, stamp, quotes):
            a = self.account
            s = ticket["symbol"]
            day = ticket["day"]
            side = ticket["side"]
            if side == "BUY" and ticket["reason"] != "add":
                super().execute(ticket, d, stamp, quotes)
                if ticket["qty"]:
                    t = self.trades[s]
                    # Entry sizing uses 2 times the scaled N. Keep the original
                    # signal N for later entries and independent stop distances.
                    t.n /= cfg["stops"][0] / 2
                    assert (
                        abs(
                            t.layers[0].stop
                            - max(0.0, ticket["price"] - cfg["stops"][0] * t.n)
                        )
                        < 1e-7
                    )
                    t.draw = cfg["trail"]

                    def trigger(tr, high, close, low, moving, layered):
                        tr.high = max(tr.high, high)
                        if tr.draw:
                            tr.trail = max(tr.trail, tr.high * (1 - tr.draw))
                        all_legs = [j for j, x in enumerate(tr.layers) if x.qty]
                        if close <= tr.layers[0].stop:
                            return all_legs, "stop"
                        if (
                            close <= tr.trail
                            if tr.draw
                            else close < self.v.levels(s, self.i)[1]
                        ):
                            return all_legs, "trail" if tr.draw else "low"
                        if (
                            cfg["layered"]
                            and len(all_legs) > 1
                            and close <= tr.layers[-1].stop
                        ):
                            return [1], "layer"
                        return [], ""

                    t.trigger = MethodType(trigger, t)
                return
            tr = self.trades[s]
            if side == "SELL" and len(tr.layers) == 1:
                return super().execute(ticket, d, stamp, quotes)
            pos = a.positions[s]
            info = self.terms.get(s, self.i)
            op = quotes[s][0] if s in quotes else 0.0
            assert tr.layers[-1].day < day
            if info:
                q, status = fill_amount(
                    s,
                    side,
                    ticket["submitted"],
                    pos.shares,
                    info,
                    op,
                    ticket["limit"],
                    self.exec.share,
                    side == "SELL" and pos.locked_until and pos.locked_until > d,
                )
            else:
                q, status = 0, "no_reference"
            px = op if q else 0.0
            charges = fee(s, day, side, q, px, self.exec.slip)
            costs = fsum(charges.values())
            amt = q * px
            ticket.update(
                qty=q, price=px, status=status, amount=amt, open=op, **charges
            )
            self.orders.append(ticket)
            if not q:
                return
            if side == "BUY":
                assert amt + costs <= ticket["reserved"] + 1e-5
                pos.shares += q
                a.cash -= amt + costs
                dist = cfg["stops"][len(tr.layers)] * tr.n
                stop = max(0.0, px - dist)
                if not cfg["layered"]:
                    stop = max(stop, tr.layers[0].stop)
                    pos.stop = stop
                    for leg in tr.layers:
                        leg.stop = stop
                tr.layers.append(Leg(day, q, px, stop, -amt - costs))
                tr.bought += amt + costs
                tr.nominal += q * dist
            else:
                pos.shares -= q
                a.cash += amt - costs
                distribute_sale(tr.layers, q, px, costs)
                if not pos.shares:
                    self.close_trade(s, day)
                    self.sells.pop(s)
                    del a.positions[s], self.trades[s]
                else:
                    assert ticket["reason"] == "layer" and tr.layers[-1].qty == 0
                    tr.blocked = True
                    tr.reduced = True
                    self.sells.pop(s)
            assert pos.shares == sum(leg.qty for leg in tr.layers) and a.cash >= -1e-5

    b = Step(m, x, pol, pool)
    b.p = dict(pol, risks=[cfg["risks"][0]])
    return b
