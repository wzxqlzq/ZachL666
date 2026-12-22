"""Sub-bar execution for the ABC long sleeve. All order prices quoted in yuan."""

from datetime import time
from math import ceil
from .positive import PositiveStrategy, PositiveEngine
from .engine import StockEngine, auction_cap
from .ladders import down

DESIGNS = {
    "drip": (0, "none"),
    "idle": (0, "none"),
    "A": (0.5, "center"),
    "B1": (1, "center"),
    "B15": (1.5, "center"),
    "AU": (0.5, "upper"),
    "B1U": (1, "upper"),
    "B15U": (1.5, "upper"),
    "C": (0, "center"),
}


def fen(p):
    return round(p * 100)


def confirm(low, bid, close, center):
    if low < bid < close < center:
        return min(close + 1, center - 1)
    return None


def sell_action(o, h, low, target, stop, pen):
    # An opening gap can resolve the order before the extremes. If the
    # sequence is unknown later inside the bar, the stop takes priority.
    if o >= target + pen:
        return "target", o
    if low <= stop:
        return "trigger", None
    if h >= target + pen:
        return "target", target
    return "wait", None


class RevertStrategy(PositiveStrategy):
    def on_bars(self, bars):
        e = self.strategy_engine
        if e.auction:
            return
        b = bars[self.vt]
        now = b.datetime.time()
        if now == time(10):
            e.q = e.quotes[e.day]
            e.allowed = (
                e.built
                and not e.started_open
                and e.design not in ("drip", "idle")
                and e.q["flat"]
                and e.q["eligible"]
                and e.q["bid"] >= fen(e.session.lower)
            )
            limit = min(e.session.upper, down(b.close_price * 1.02))
            if not e.built:
                e.invest("core", limit)
            elif e.dividend:
                e.invest("div" + e.day, limit)
            if e.allowed and e.design != "C":
                e.enter(e.q["bid"] / 100)
            e.swing_low = 10**6
        elif now < time(14, 30) and e.allowed and e.design == "C":
            e.swing_low = min(e.swing_low, fen(b.low_price))
            cap = confirm(e.swing_low, e.q["bid"], fen(b.close_price), e.q["center"])
            if cap:
                e.allowed = False
                e.enter(min(cap / 100, e.session.upper))
        if now == time(14, 30):
            for oid in list(e.active_limit_orders):
                if e.tickets[oid]["leg"] != "old":
                    self.cancel_order(oid)
            if e.pending and e.pending["buy"] < e.day and not e.reason:
                e.force("timeout")
        if now == time(15):
            self.cancel_all()


class RevertEngine(PositiveEngine):
    strategy_type = RevertStrategy

    def __init__(self, *args, design, quotes, **kwargs):
        self.design = design
        self.quotes = quotes
        self.mult, self.aim = DESIGNS[design]
        self.reason = ""
        self.ambiguous = 0
        self.no_funds = 0
        self.exit_due = False
        super().__init__(
            *args,
            design={"drip": "drip", "idle": "idle10"}.get(design, "fixed10"),
            **kwargs,
        )
        self.unit = int(self.capital // 100)

    def enter(self, limit):
        if not self.built or self.pending or self.overnight < self.unit:
            return
        if self.unit * limit + self.fee_buy(self.unit, limit) > self.pot + 1e-6:
            self.no_funds += 1
            return
        self.buy_order("add", limit, self.unit)

    def exit_order(self):
        p = self.pending
        if p["n"] > self.overnight:
            raise ValueError("insufficient overnight lots")
        px = (
            self.session.lower
            if self.auction or self.reason
            else max(self.session.lower, p["target"] / 100)
        )
        if px <= self.session.upper:
            self.ask("old", px, p["n"])

    def pre_open(self):
        self.book_payout()
        marks = self.signals.get(self.day, ())
        cap = auction_cap(self.case, self.session)
        if "old" in marks and self.pending:
            self.exit_due = True
        if self.exit_due:
            self.exit_order()
        for key in marks:
            if key == "core" and not self.built or key.startswith("div") and self.built:
                self.invest(key, cap)
            elif key == "add":
                self.enter(cap)

    def execute(self, order, price):
        StockEngine.execute(self, order, price)
        f = self.fills[-1]
        n = int(f["shares"])
        leg = f["leg"]
        if leg == "core":
            self.built = True
        elif leg == "add":
            if self.pending or n > self.overnight or n != self.unit:
                raise ValueError("invalid sleeve purchase")
            cost = round(n * price + self.fee_buy(n, price), 2)
            self.pot = round(self.pot - cost, 2)
            target = stop = 0
            if not self.auction:
                target = self.q[self.aim]
                stop = (
                    self.swing_low - 1
                    if self.design == "C"
                    else fen(price) - ceil(self.mult * self.q["atr"] - 1e-8)
                )
            self.pending = dict(
                buy=self.day,
                entry=price,
                n=n,
                cost=cost,
                received=0,
                day_index=len(self.ledger),
                bar=self.datetime,
                target=target,
                stop=stop,
                orig_target=target,
                orig_stop=stop,
                trigger=None,
            )
        elif leg == "old":
            p = self.pending
            if not p or n != p["n"] or self.datetime <= p["bar"]:
                raise ValueError("invalid exit")
            net = round(n * price - self.fee_sell(n, price), 2)
            self.pot = round(self.pot + net, 2)
            self.overnight -= n
            self.rounds.append(
                dict(
                    **p,
                    sell=self.day,
                    exit_bar=self.datetime,
                    exit=price,
                    sold=n,
                    net=net,
                    surplus=round(net + p["received"] - p["cost"], 2),
                    duration=len(self.ledger) - p["day_index"],
                    reason="auction" if self.auction else (self.reason or "target"),
                )
            )
            self.pending = None
            self.reason = ""
            self.exit_due = False

    def force(self, reason):
        self.reason = reason
        self.pending["trigger"] = self.datetime
        for oid in list(self.active_limit_orders):
            if self.tickets[oid]["leg"] == "old":
                self.strategy.cancel_order(oid)
        self.exit_order()

    def cross_order(self):
        if self.auction:
            return super().cross_order()
        if self.bar_end.time() == time(10):
            self.started_open = bool(self.pending)
            self.datetime = self.bar_end.replace(hour=9, minute=15)
            self.book_payout()
            p = self.pending
            if p:
                # Total-return barriers. Corporate action is known before trading.
                div = 100 * p["received"] / p["n"]
                p["target"] = ceil(p["orig_target"] - div - 1e-8)
                p["stop"] = int((p["orig_stop"] - div + 1e-8) // 1)
                self.exit_order()
        if self.active_limit_orders or self.pending:
            for b in self.sub[self.bar_end]:
                self.datetime = b.datetime
                self.tick += 1
                if not b.volume:
                    continue
                o, h, low = map(fen, (b.open_price, b.high_price, b.low_price))
                if (
                    self.pending
                    and not self.reason
                    and self.pending["target"] > fen(self.session.upper)
                    and low <= self.pending["stop"]
                ):
                    self.force("stop")
                    continue
                for order in list(self.active_limit_orders.values()):
                    limit = fen(order.price)
                    if order.reference != "old":
                        c_entry = self.design == "C" and order.reference == "add"
                        if (
                            o if c_entry else low
                        ) <= limit - self.penetration and low < fen(self.session.upper):
                            px = o if o <= limit - self.penetration else limit
                            self.execute(order, px / 100)
                            if order.reference == "add":
                                if low <= self.pending["stop"]:
                                    self.force("stop")
                                else:
                                    self.exit_order()
                        elif c_entry:
                            self.strategy.cancel_order(order.vt_orderid)
                        continue
                    if self.reason:
                        if o > fen(self.session.lower):
                            self.execute(order, o / 100)
                        continue
                    action, price = sell_action(
                        o, h, low, limit, self.pending["stop"], self.penetration
                    )
                    if action == "trigger":
                        self.ambiguous += int(h >= limit + self.penetration)
                        self.force("stop")
                    elif action == "target" and price > fen(self.session.lower):
                        self.execute(order, price / 100)
                if not self.pending and not self.active_limit_orders:
                    break
        self.datetime = self.bar_end
