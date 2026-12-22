"""Hold a core, reinvest distributions, and book each sell/buy-back independently."""

from dataclasses import dataclass
from datetime import time
from math import floor

from .adaptive import AdaptiveEngine
from .decade import BASE, DESIGNS, DecadeGrid
from .engine import auction_cap
from .ladders import down, up
from .phase import direction


@dataclass(frozen=True)
class Policy:
    title: str
    split: bool = False
    discount: float = 0
    days: int = 0
    filter_up: bool = False
    dip: int = 0


PLANS = {
    "cash": Policy("分红留现金"),
    "drip": Policy("直接复投"),
    "control": Policy("拆单复投对照", True),
    "dip5": Policy("分红低吸 5 日", dip=5),
    "dip20": Policy("分红低吸 20 日", dip=20),
    "wait": Policy("回落 1% 才买", True, 0.01),
    "day05": Policy("当日等 0.5%", True, 0.005, 1),
    "day1": Policy("当日等 1%", True, 0.01, 1),
    "week05": Policy("5 日等 0.5%", True, 0.005, 5),
    "week1": Policy("5 日等 1%", True, 0.01, 5),
    "month1": Policy("20 日等 1%", True, 0.01, 20),
    "month2": Policy("20 日等 2%", True, 0.02, 20),
    "filter": Policy("5 日等 1% 避涨", True, 0.01, 5, True),
}
TRADE = ("r1", "r2")
BENCH = {"cash", "drip", "control"}


def lots_for(budget, price, buy_fee):
    n = floor((budget + 1e-8) / price / 100) * 100
    while n > 0 and n * price + buy_fee(n, price) > budget + 1e-7:
        n -= 100
    return max(n, 0)


def parts(n):
    size = n // 1000 * 100
    return {"core": n - 2 * size, "r1": size, "r2": size}


def due(age, days, stamp):
    return bool(days and (age >= days or (age == days - 1 and stamp >= time(14))))


def ask_pair(mid, atr, price):
    step = max(0.01, atr / 2, mid * 0.0035)
    return tuple(up(max(mid + i * step, price + 0.01)) for i in (2, 3))


class ShareGrid(DecadeGrid):
    def on_init(self):
        super().on_init()
        self.pending = None

    def after_fills(self, sold, mark):
        # Maintain orders on other legs. New bids wait until the 30m close.
        pass

    def on_bars(self, bars):
        super().on_bars(bars)
        e = self.strategy_engine
        bar = bars[self.vt]
        t = bar.datetime.time()
        if e.auction or not e.live or t == time(10) or t >= time(14, 30):
            return
        if t == time(13, 30):
            for oid in list(e.active_limit_orders):
                if e.tickets[oid]["side"] == "SELL":
                    self.cancel_order(oid)
        if t == time(14):
            self.cancel_all()
            self.dividend_order(bar.close_price, t)
        if e.wallets:
            self.replacements(bar.close_price, t)

    def replacements(self, mark, t):
        e = self.strategy_engine
        p = e.plan
        working = {e.tickets[oid]["leg"] for oid in e.active_limit_orders}
        for leg, lot in e.wallets.items():
            if leg in working:
                continue
            forced = due(self.session_no - lot["session"], p.days, t)
            limit = (
                min(e.session.upper, up(mark + 0.02))
                if forced
                else down(lot["price"] * (1 - p.discount))
            )
            e.buy_cash(
                leg,
                max(e.session.lower, limit) if forced else limit,
                lot["money"],
                "deadline" if forced else "discount",
            )

    def dividend_order(self, mark, t):
        e = self.strategy_engine
        if self.pending is None:
            return
        key, start, limit = self.pending
        if key in self.lots:
            self.pending = None
            return
        if due(self.session_no - start, e.plan.dip, t):
            limit = min(e.session.upper, down(mark * 1.02))
        e.buy_cash(key, limit, e.unassigned(), "payout")

    def quote(self, atr, mark, event):
        e = self.strategy_engine
        p = e.plan
        cross = min(e.session.upper, down(mark * 1.02))
        if not self.lots:
            e.initial(cross)
            return
        if e.dividend > 0 and e.design != "cash":
            key = "div" + e.day
            if p.dip:
                if self.pending is not None and self.pending[0] not in self.lots:
                    raise ValueError("Payout overlap")
                self.pending = (key, self.session_no, down(mark * 0.99))
            else:
                e.buy_cash(key, cross, e.unassigned(), "payout")
        self.dividend_order(mark, time(10))
        self.replacements(mark, time(10))
        if not p.discount or p.filter_up and direction(list(self.history)) == 1:
            return
        for leg, px in zip(TRADE, ask_pair(self.mid, atr, mark), strict=True):
            lot = self.lots.get(leg)
            if lot and lot.day < e.day:
                e.ask(leg, px, lot.shares)


class ShareEngine(AdaptiveEngine):
    grid_type = ShareGrid

    def __init__(self, *args, design, prior=(), **kwargs):
        self.design = design
        self.plan = PLANS[design]
        self.setting = DESIGNS["hold"]
        self.prior = prior
        self.wallets = {}
        self.rounds = []
        self.reasons = {}
        super().__init__(*args, key=BASE, **kwargs)

    def buy_fee(self, n, px):
        return sum(self.fee("BUY", n, px).values())

    def unassigned(self):
        return round(self.cash - sum(x["money"] for x in self.wallets.values()), 6)

    def place(self, leg, px, n, why):
        if n:
            cost = round(n * px + self.buy_fee(n, px), 6)
            self.submit(leg, True, px, n, n, cost)
            self.reasons[next(reversed(self.tickets))] = why
            if (
                sum(self.tickets[k]["reserve"] for k in self.active_limit_orders)
                > self.cash + 1e-5
            ):
                raise ValueError("Overreserved")

    def initial(self, px):
        n = lots_for(self.cash, px, self.buy_fee)
        if self.plan.split:
            while (
                n > 0
                and n * px + sum(self.buy_fee(q, px) for q in parts(n).values())
                > self.cash + 1e-7
            ):
                n -= 100
            for leg, q in parts(n).items():
                self.place(leg, px, q, "initial")
        else:
            self.place("core", px, n, "initial")

    def buy_cash(self, leg, px, money, why):
        if self.session.lower <= px <= self.session.upper:
            n = lots_for(money, px, self.buy_fee)
            self.place(leg, px, n, why)

    def pre_open(self):
        entries, exits = self.signals.get(self.day, ((), ()))
        price = auction_cap(self.case, self.session)
        if "core" in entries and not self.strategy.lots:
            self.initial(price)
            return
        for leg in entries:
            if leg in self.strategy.lots:
                continue
            if leg in self.wallets:
                self.buy_cash(leg, price, self.wallets[leg]["money"], "auction")
            elif leg.startswith("div"):
                self.buy_cash(leg, price, self.unassigned(), "payout")
        for leg in exits:
            if leg in self.strategy.lots:
                self.ask(leg, self.session.lower, self.strategy.lots[leg].shares)

    def execute(self, order, price):
        super().execute(order, price)
        f = self.fills[-1]
        leg = f["leg"]
        n = f["shares"]
        fees = sum(f[k] for k in ("commission", "transfer", "stamp_tax", "slippage"))
        if f["side"] == "SELL":
            assert leg in TRADE and leg not in self.wallets
            self.wallets[leg] = dict(
                sell=self.day,
                session=self.strategy.session_no,
                price=price,
                sold=n,
                money=round(n * price - fees, 6),
                sell_fee=fees,
            )
        elif leg in self.wallets:
            old = self.wallets.pop(leg)
            residue = round(old["money"] - price * n - fees, 6)
            if residue < 0:
                raise ValueError("Cross-funded buyback")
            self.rounds.append(
                dict(
                    leg=leg,
                    **old,
                    buy=self.day,
                    buy_price=price,
                    bought=n,
                    net=n - old["sold"],
                    cash=residue,
                    buy_fee=fees,
                    reason=self.reasons[f["order"]],
                    duration=self.strategy.session_no - old["session"],
                )
            )
        if self.unassigned() < -1e-5:
            raise ValueError("Negative free cash")
