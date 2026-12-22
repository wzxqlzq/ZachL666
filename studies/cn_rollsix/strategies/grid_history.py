"""Single-stock Shanghai regular sessions, July 2010 to December 2020."""

from datetime import time
from functools import lru_cache
from decimal import Decimal, ROUND_HALF_UP
from .grid_inventory import InventoryEngine


def cents(x):
    return float(x.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


class HistoryRules:
    def __init__(self, standard):
        self.standard = standard
        self.buy_lots = standard.buy_lots

    @staticmethod
    def max_qty(symbol, day):
        if symbol != "601288.SSE" or not "2010-07-16" <= day <= "2020-12-31":
            raise ValueError((symbol, day))
        return 1_000_000

    def limits(self, day, ref):
        self.max_qty("601288.SSE", day)
        px = Decimal(str(ref))
        result = cents(px * Decimal(".9")), cents(px * Decimal("1.1"))
        if day >= "2017" and result != self.standard.limit_prices(
            "601288.SSE", day, ref
        ):
            raise ValueError("reference")
        return result

    def costs(self, symbol, day, side, qty, price, commission=0.000084, minimum=5.0):
        if not (
            side in ("BUY", "SELL")
            and 0 < qty <= self.max_qty(symbol, day)
            and qty % 100 == 0
            and commission == 0.000084
            and minimum == 5.0
        ):
            raise ValueError("Only ABC regular lots")
        if day >= "2017":
            return self.standard.costs(
                symbol, day, side, qty, price, commission=commission, minimum=minimum
            )
        return earlier(day, side, int(qty), price)


def earlier(day, side, n, px):
    value = Decimal(str(px)) * n
    broker = cents(max(Decimal(5), value * Decimal(".000084")))
    tax = cents(value * Decimal(".001")) if side == "SELL" else 0.0
    if day < "2012-06-01":
        transfer = cents(max(Decimal(1), n * Decimal(".001")))
    elif day < "2012-09-01":
        transfer = cents(n * Decimal(".00075"))
    elif day < "2015-08-01":
        transfer = cents(n * Decimal(".0006"))
    else:
        transfer = cents(value * Decimal(".00002"))
    return dict(
        commission=broker,
        stamp=tax,
        transfer=transfer,
        total=round(broker + tax + transfer, 2),
    )


@lru_cache(maxsize=100000)
def expense(day, d, n, px):
    anchor = (
        "2010-07-16"
        if day < "2012-06-01"
        else "2012-06-01"
        if day < "2012-09-01"
        else "2012-09-01"
        if day < "2015-08-01"
        else "2015-08-01"
    )
    return earlier(anchor, "BUY" if d == 1 else "SELL", n, px / 100)["total"]


WARM = {
    "atr": 11,
    "mean": 20,
    "channel": 20,
    "channelpos": 20,
    "boll": 20,
    "filter": 30,
    "break": 20,
    "rsi": 15,
}


class HistoricalEngine(InventoryEngine):
    def __init__(self, *args, actions, counts, **kw):
        super().__init__(*args, **kw)
        self.actions = actions
        self.counts = counts
        self.due = None
        self.locked = 0.0
        self.arrival = 0.0
        self.released = 0.0

    def fee_at(self, d, n, px):
        if not n:
            return 0.0
        return self.expense(self.day, d, int(n), px)

    def book(self, orders):
        if (
            self.counts[self.day] < WARM.get(self.key, 0)
            and self.started
            and self.payout_start is None
        ):
            return {}
        return super().book(orders)

    def distribute(self, callback):
        # StockEngine already credits NAV at ex. Lock this claim in escrow
        # until the cash date and let the original strategy spend it only then.
        earned = self.dividend
        if earned:
            if self.locked or self.day not in self.actions:
                raise ValueError("unexpected action")
            self.due = self.actions[self.day]["pay"]
            self.locked = earned
            self.escrow = round(self.escrow + earned, 2)
        self.arrival = 0.0
        if self.day == self.due:
            self.arrival = self.locked
            self.released = round(self.released + self.arrival, 2)
            self.escrow = round(self.escrow - self.arrival, 2)
            self.locked = 0.0
            self.due = None
        self.dividend = self.arrival
        callback()
        self.dividend = earned

    def pre_open(self):
        self.distribute(super().pre_open)

    def intraday(self):
        self.distribute(super().intraday)

    def place(self, o):
        available = (
            self.cash
            - self.locked
            - sum(self.tickets[oid]["reserve"] for oid in self.active_limit_orders)
        )
        placed = super().place(o)
        if placed and self.tickets[placed[1].vt_orderid]["reserve"] > available + 1e-5:
            raise ValueError("unpaid dividend used")
        return placed

    def new_bars(self, dt):
        super().new_bars(dt)
        if dt.time() == time(15):
            r = self.ledger[-1]
            if self.locked > r["escrow"] + 1e-6:
                raise ValueError("uncovered receivable")
            r.update(
                receivable=self.locked,
                paid=self.arrival,
                settled=round(self.cash - self.locked, 2),
            )

    def run_backtesting(self):
        super().run_backtesting()
        owed = {}
        paid = 0
        start_pos = 0
        for r in self.ledger:
            d = r["day"]
            if d in self.actions:
                event = self.actions[d]
                owed[event["pay"]] = round(event["amount"] * start_pos, 2)
            due = owed.pop(d, 0)
            paid += due
            if (
                abs(due - r["paid"]) > 1e-5
                or abs(sum(owed.values()) - r["receivable"]) > 1e-5
            ):
                raise ValueError("payment calendar")
            start_pos = r["shares"]
        if self.locked or abs(paid - self.released) > 1e-5:
            raise ValueError("unpaid entitlement")
