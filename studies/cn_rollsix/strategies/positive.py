"""Buy first, then release only overnight inventory. Dedicated revolving cash."""

from dataclasses import dataclass
from datetime import time
from vnpy.trader.constant import Direction
from .rollsix import RollSix, Lot
from .engine import StockEngine, auction_cap
from .shares import lots_for
from .ladders import down, up

FUNDS = {"05": 0.05, "10": 0.10, "15": 0.15, "div": 0}
LABELS = {"05": "预留 5%", "10": "预留 10%", "15": "预留 15%", "div": "首笔股息"}
TARGETS = {"one": 0.01, "even": 0, "two": 0.02, "fixed": 0.01}


@dataclass(frozen=True)
class Policy:
    fund: str
    mode: str

    @property
    def active(self):
        return self.mode in TARGETS


PLANS = {"drip": Policy("none", "drip")}
for mode in ("idle", "one", "even", "two", "fixed"):
    for group in FUNDS:
        if mode != "fixed" or group == "10":
            PLANS[mode + group] = Policy(group, mode)


def bid_price(mid, atr, mark):
    return down(min(mid - max(0.01, 0.5 * atr, 0.0035 * mid), mark - 0.01))


def size(budget, limit, overnight, fee, fixed=False):
    n = min(lots_for(budget, limit, fee), overnight + 100)
    if fixed:
        return 10000 if n >= 10000 else 0
    return n if n >= 200 else 0


def ask_price(px, n, paid, received, target, sell_fee):
    m = n - 100
    if m < 100:
        raise ValueError("A sale and retained lot are both required")
    limit = up(max(0.01, px * (1 + target) - received / n, (paid - received) / m))
    while limit * m - sell_fee(m, limit) + received < paid - 1e-7:
        limit = round(limit + 0.01, 2)
    return limit


class PositiveStrategy(RollSix):
    def on_init(self):
        super().on_init()
        for bar, _ in self.strategy_engine.prior:
            self.atr.push(bar)

    def on_trade(self, trade):
        e = self.strategy_engine
        if trade.direction == Direction.LONG:
            stock = self.lots.get("locked")
            self.lots["locked"] = Lot(
                e.day, int(trade.volume) + (stock.shares if stock else 0), 0.0
            )
        else:
            lot = self.lots["old"]
            remains = lot.shares - int(trade.volume)
            if lot.day >= e.day or remains < 0:
                raise ValueError("Attempted sale of new shares")
            if remains:
                self.lots["old"] = Lot(lot.day, remains, 0.0)
            else:
                self.lots.pop("old")

    def after_fills(self, sold, mark):
        # Replacement orders can only be sent at the close of a 30-minute bar.
        pass

    def on_bars(self, bars):
        bar = bars[self.vt]
        atr = self.atr.push(bar)
        e = self.strategy_engine
        if e.auction or not e.live:
            return
        now = bar.datetime.time()
        if now == time(10):
            if atr is None:
                raise ValueError("No ATR")
            e.book_payout()
            limit = min(e.session.upper, down(bar.close_price * 1.02))
            if not e.built:
                e.invest("core", limit)
                return
            if e.dividend:
                e.invest("div" + e.day, limit)
            if e.rule.active and not e.pending:
                mid = (bar.high_price + bar.low_price) / 2
                e.enter(bid_price(mid, atr, bar.close_price))
        if now == time(13, 30):
            for oid in list(e.active_limit_orders):
                if e.tickets[oid]["leg"] == "add":
                    self.cancel_order(oid)
        if now >= time(14, 30):
            self.cancel_all()
        elif e.pending and not any(
            e.tickets[o]["side"] == "SELL" for o in e.active_limit_orders
        ):
            e.exit_order()


class PositiveEngine(StockEngine):
    strategy_type = PositiveStrategy

    def __init__(self, *args, design, prior=(), **kwargs):
        self.rule = PLANS[design]
        self.prior = prior
        super().__init__(*args, **kwargs)
        self.seed = round(self.capital * FUNDS.get(self.rule.fund, 0), 2)
        self.pot = self.seed
        self.built = False
        self.pending = None
        self.rounds = []
        self.payout_days = set()
        self.released = 0

    def new_bars(self, dt):
        if dt.time() == time(10):
            old = self.strategy.get_pos(self.vt)
            self.strategy.lots = {"old": Lot(self.day, int(old), 0.0)} if old else {}
            self.overnight = int(old)
        super().new_bars(dt)
        if dt.time() == time(15) and self.live:
            p = self.pending
            self.ledger[-1].update(
                seed=self.seed,
                pot=self.pot,
                open_qty=p["n"] if p else 0,
                open_cash=p["cost"] if p else 0,
                open_div=p["received"] if p else 0,
                cycles=len(self.rounds),
            )
            if not -1e-6 <= self.pot <= self.cash + 1e-6:
                raise ValueError("Cash identity")

    def book_payout(self):
        if self.day in self.payout_days:
            raise ValueError("Payout processed twice")
        self.payout_days.add(self.day)
        if not self.dividend:
            return
        if self.rule.fund == "div" and not self.seed:
            self.seed = self.pot = self.dividend
        elif self.pending:
            credited = round(self.pending["n"] * self.session.dividend, 2)
            self.pending["received"] = round(self.pending["received"] + credited, 2)
            self.pot = round(self.pot + credited, 2)

    def fee_buy(self, n, px):
        return sum(self.fee("BUY", n, px).values())

    def fee_sell(self, n, px):
        return sum(self.fee("SELL", n, px).values())

    def buy_order(self, key, limit, n):
        if not n:
            return
        reserve = round(limit * n + self.fee_buy(n, limit), 6)
        if (
            reserve + sum(self.tickets[t]["reserve"] for t in self.active_limit_orders)
            > self.cash + 1e-6
        ):
            raise ValueError("Insufficient cash before sale")
        self.submit(key, True, limit, n, n, reserve)

    def invest(self, key, limit):
        self.buy_order(key, limit, lots_for(self.cash - self.pot, limit, self.fee_buy))

    def enter(self, limit):
        if (
            self.pending
            or not self.built
            or not self.session.lower <= limit <= self.session.upper
        ):
            return
        n = size(
            self.pot, limit, self.overnight, self.fee_buy, self.rule.mode == "fixed"
        )
        self.buy_order("add", limit, n)

    def exit_order(self):
        p = self.pending
        m = p["n"] - 100
        if m > self.overnight:
            raise ValueError("Not enough settled shares")
        if self.auction:
            px = self.session.lower
        else:
            px = max(
                self.session.lower,
                ask_price(
                    p["entry"],
                    p["n"],
                    p["cost"],
                    p["received"],
                    TARGETS[self.rule.mode],
                    self.fee_sell,
                ),
            )
        self.ask("old", px, m)

    def execute(self, order, price):
        super().execute(order, price)
        f = self.fills[-1]
        n = f["shares"]
        leg = f["leg"]
        if leg == "core":
            self.built = True
        elif leg == "add":
            if self.pending or n - 100 > self.overnight:
                raise ValueError("Unsupported entry")
            cost = round(price * n + self.fee_buy(n, price), 2)
            self.pot = round(self.pot - cost, 2)
            self.pending = dict(
                buy=self.day,
                entry=price,
                n=n,
                cost=cost,
                received=0.0,
                day_index=len(self.ledger),
                bar=self.bar_end,
            )
        elif leg == "old":
            p = self.pending
            if not p or n != p["n"] - 100 or self.bar_end <= p["bar"]:
                raise ValueError("Invalid sequence")
            net = round(price * n - self.fee_sell(n, price), 2)
            surplus = round(net + p["received"] - p["cost"], 2)
            if not self.auction and surplus < 0:
                raise ValueError("Cash outlay not recovered")
            self.pot = round(self.pot + net, 2)
            self.overnight -= n
            self.rounds.append(
                dict(
                    **p,
                    sell=self.day,
                    exit_bar=self.bar_end,
                    exit=price,
                    sold=n,
                    net=net,
                    surplus=surplus,
                    duration=len(self.ledger) - p["day_index"],
                )
            )
            self.pending = None
        if not -1e-6 <= self.pot <= self.cash + 1e-6:
            raise ValueError("Cross-financing")

    def pre_open(self):
        self.book_payout()
        marks = self.signals.get(self.day, ())
        cap = auction_cap(self.case, self.session)
        for key in marks:
            if key == "core" and not self.built:
                self.invest(key, cap)
            elif key.startswith("div") and self.built:
                self.invest(key, cap)
            elif key == "add" and self.rule.active:
                self.enter(cap)
            elif key == "old" and self.pending:
                self.exit_order()


def tomorrow(ledger, fills):
    by_day = {}
    for f in fills:
        by_day.setdefault(f["day"], []).append(f["leg"])
    signals = {}
    for a, b in zip(ledger, ledger[1:], strict=False):
        tasks = by_day.get(a["day"], [])
        if "add" in tasks and "old" in tasks:
            tasks = [t for t in tasks if t not in ("add", "old")]
        if tasks:
            signals[b["day"]] = tasks
    return signals
