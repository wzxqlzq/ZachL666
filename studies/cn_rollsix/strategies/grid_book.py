"""vn.py Alpha ledger using completed 30-minute decisions and 5-minute matching."""

from datetime import time
from functools import lru_cache
from .engine import StockEngine, auction_cap
from .positive import PositiveStrategy
from .rollsix import Lot
from .grid_family import (
    Family,
    Intent,
    CONFIRM,
    CONTROLS,
    FULL,
    PAYOUT,
    aggressive,
    fen,
    lots,
    quote,
)


def sessions_for(bars, sub):
    info = {}
    for i in range(0, len(bars), 8):
        day = bars[i : i + 8]
        data = []
        for b, next_bar in zip(day[:6], day[1:7], strict=True):
            chunks = []
            for s in sub[next_bar.datetime]:
                if s.volume:
                    o, h, lo = map(fen, (s.open_price, s.high_price, s.low_price))
                    chunks.append((s.datetime, o, h, lo))
            data.append(
                (
                    b.datetime,
                    fen(b.close_price),
                    fen(b.high_price),
                    fen(b.low_price),
                    chunks,
                    fen(next_bar.high_price),
                    fen(next_bar.low_price),
                )
            )
        info[str(day[0].datetime.date())] = data
    return info


def first_hit(chunks, bid, ask, pen, upper, lower):
    for dt, o, h, lo in chunks:
        b = lo <= bid - pen and lo < upper
        a = h >= ask + pen and h > lower
        if not (a or b):
            continue
        if b and (not a or o <= bid - pen or (o < ask + pen and o - lo <= h - o)):
            return dt, 1, (o if o <= bid - pen else bid), a
        return dt, -1, (o if o >= ask + pen else ask), b
    return None


def fee_fn(rules, vt):
    @lru_cache(maxsize=100000)
    def cost(epoch, d, n, px):
        return rules.costs(
            vt,
            epoch,
            "BUY" if d == 1 else "SELL",
            n,
            px / 100,
            commission=0.000084,
            minimum=5.0,
        )["total"]

    return cost


def epoch(day):
    return (
        "2017-01-03"
        if day < "2022-04-29"
        else ("2022-04-29" if day < "2023-08-28" else "2023-08-28")
    )


class GridStrategy(PositiveStrategy):
    def on_bars(self, bars):
        pass


class GridEngine(StockEngine):
    strategy_type = GridStrategy
    prior = ()

    def __init__(self, *args, key, infos, chunks, expense, **kwargs):
        super().__init__(*args, **kwargs)
        self.key = key
        self.policy = Family(key, self.capital)
        self.infos = infos
        self.chunks = chunks
        self.expense = expense
        self.started = False
        self.budget = self.capital if key in FULL else self.capital * 0.9
        self.escrow = 0.0
        self.tape = {}
        self.ambiguous = self.reduced = self.blocked = 0
        self.payout_start = None
        self.payout_cursor = 0
        self.pending_sale = 0
        self.intents = {}
        self.current = {}
        self.index = -1
        self.qualifying = 0

    def fee_at(self, d, n, px):
        return self.expense(self.epoch, d, n, px)

    def new_bars(self, dt):
        morning = dt.time() == time(10)
        if morning:
            self.index += 1
            self.pos0 = int(self.strategy.get_pos(self.vt))
            self.strategy.lots = (
                {"old": Lot(self.day, self.pos0, 0.0)} if self.pos0 else {}
            )
            self.free = self.pos0
            self.epoch = epoch(str(dt.date()))
            self.current = {}
        super().new_bars(dt)
        if not morning:
            r = self.ledger[-1]
            if not -1e-5 <= self.escrow <= self.cash + 1e-5:
                raise ValueError(("budget", self.day, self.escrow, self.cash))
            r.update(
                escrow=self.escrow,
                depth=sum(t.d for t in self.policy.stack),
                old=self.free,
            )
            if self.current:
                self.tape[self.day] = self.current

    def pre_open(self):
        self.escrow = round(self.escrow + self.dividend, 2)
        x = self.signals.get(self.day, {})
        cap = fen(auction_cap(self.case, self.session))
        if x.get("core") and not self.started:
            self.place(Intent(1, cap, 0, "core"))
        elif x.get("payout") and self.started:
            self.place(Intent(1, cap, 0, "payout", frac=x["payout"]))
        delta = x.get("delta", 0)
        if self.pending_sale:
            delta -= self.pending_sale
            self.pending_sale = 0
        if self.started and delta:
            d = 1 if delta > 0 else -1
            self.place(
                Intent(
                    d, cap if d == 1 else fen(self.session.lower), abs(delta), "copy"
                )
            )

    def place(self, o):
        s = self.session
        d = o.d
        if d == 1 and o.px < fen(s.lower) or d == -1 and o.px > fen(s.upper):
            return None
        px = min(max(o.px, fen(s.lower)), fen(s.upper))
        if d == 1:
            avail = self.cash - sum(
                self.tickets[k]["reserve"] for k in self.active_limit_orders
            )
            if o.action == "core":
                budget = self.budget
            elif o.action == "payout":
                budget = self.escrow * o.frac
            else:
                budget = max(0, avail - self.escrow)
            budget = min(avail, budget)
            n = min(o.n if o.n else 1000000, lots(budget * 100 / px))
            if o.n == 0 and o.action not in {"core", "payout"}:
                return None
            while n and n * px / 100 + self.fee_at(d, n, px) > budget + 1e-6:
                n -= 100
            reserve = round(n * px / 100 + self.fee_at(d, n, px), 2) if n else 0
        else:
            n = min(o.n, self.free)
            reserve = 0
        if not n or n < o.n and o.action in {"close", "close_all"}:
            self.blocked += 1
            return None
        if n < o.n:
            self.reduced += 1
        leg = "old" if d < 0 else o.action
        self.submit(leg, d == 1, px / 100, n, o.n or n, reserve)
        oid = next(reversed(self.active_limit_orders))
        self.intents[oid] = o
        self.tickets[oid]["action"] = o.action
        return (px, self.active_limit_orders[oid])

    def execute(self, order, price):
        super().execute(order, price)
        o = self.intents[order.vt_orderid]
        f = self.fills[-1]
        f["action"] = o.action
        n = int(f["shares"])
        px = fen(price)
        cost = self.fee_at(o.d, n, px)
        if o.d < 0:
            self.free -= n
        if o.action == "core":
            self.started = True
            self.escrow = round(self.budget - n * price - cost, 2)
            self.current["core"] = 1
        elif o.action == "payout":
            self.escrow = round(self.escrow - n * price - cost, 2)
            prev = self.current.get("payout", 0)
            self.current["payout"] = 1 - (1 - prev) * (1 - o.frac)
            self.payout_cursor += 1
        else:
            self.current["delta"] = self.current.get("delta", 0) + o.d * n
            if not self.auction:
                self.policy.filled(o, n, px, cost)

    def payout(self, mark):
        age = self.index - self.payout_start
        if self.key in PAYOUT and age < 4:
            if self.key == "delay" or self.payout_cursor >= 3:
                return []
            quote_px = (
                quote(self.payout_anchor * (1 - (self.payout_cursor + 1) * 0.01), 1)
                if self.key == "divgrid"
                else aggressive(mark, 1)
            )
            return [Intent(1, quote_px, 0, "payout", frac=1 / (3 - self.payout_cursor))]
        return [Intent(1, aggressive(mark, 1), 0, "payout", frac=1)]

    def book(self, orders):
        sides = {}
        for o in orders:
            if o.d not in sides:
                ans = self.place(o)
                if ans:
                    sides[o.d] = ans
        if 1 in sides and -1 in sides and sides[1][0] >= sides[-1][0]:
            raise ValueError(("crossed quotes", self.day, self.key, orders))
        return sides

    def intraday(self):
        q = self.infos[self.day]
        self.policy.begin(q, self.session.dividend, self.day)
        self.escrow = round(self.escrow + self.dividend, 2)
        if self.dividend and self.key != "cash":
            self.payout_start = self.index
            self.payout_anchor = q.mark
            self.payout_cursor = 0
        mode = (
            "core"
            if not self.started
            else ("payout" if self.payout_start is not None else "trade")
        )
        if mode == "trade" and self.key in CONTROLS | PAYOUT:
            return
        sides = {}
        rebook = True
        lo, hi = fen(self.session.lower), fen(self.session.upper)
        for i, (dt, mark, high, low, chunks, mx, mn) in enumerate(
            self.chunks[self.day]
        ):
            self.datetime = dt
            self.tick += 1
            if rebook:
                self.strategy.cancel_all()
                if mode == "core":
                    orders = [Intent(1, aggressive(mark, 1), 0, "core")]
                elif mode == "payout":
                    orders = self.payout(q.mark)
                else:
                    orders = self.policy.proposals(
                        i,
                        mark,
                        high,
                        low,
                        self.strategy.get_pos(self.vt),
                        self.cash,
                        self.fee_at,
                    )
                sides = self.book(orders)
                bid = sides[1][0] if 1 in sides else -10000
                ask = sides[-1][0] if -1 in sides else 100000
            rebook = mode == "trade" and (
                self.key in CONFIRM or getattr(self.policy, "refresh", False)
            )
            if mn > bid - self.penetration and mx < ask + self.penetration:
                if not sides and not rebook:
                    break
                continue
            result = first_hit(chunks, bid, ask, self.penetration, hi, lo)
            if result:
                self.datetime, d, px, both = result
                self.ambiguous += int(both)
                self.tick += 1
                self.execute(sides[d][1], px / 100)
                self.strategy.cancel_all()
                rebook = True
                if mode == "core" or (
                    mode == "payout"
                    and (
                        self.key != "divgrid"
                        or self.index - self.payout_start >= 4
                        or self.payout_cursor >= 3
                    )
                ):
                    break
        self.datetime = (
            self.chunks[self.day][-1][4][-1][0]
            if self.chunks[self.day][-1][4]
            else self.bar_end
        )
        self.strategy.cancel_all()
        if mode == "payout" and (
            self.key not in PAYOUT
            or self.payout_cursor >= 3
            or self.index - self.payout_start >= 4
        ):
            self.payout_start = None

    def cross_order(self):
        # Only the session endpoints drive the vn.py daily ledger. Within
        # a session each intent is submitted before inspecting its next 5m bars.
        if self.auction:
            if self.bar_end.time() == time(10):
                active = list(self.active_limit_orders.values())
                super().cross_order()
                self.pending_sale = sum(
                    int(t.volume)
                    for t in active
                    if t.reference == "old" and not t.traded
                )
        elif self.bar_end.time() == time(15):
            self.intraday()
        self.datetime = self.bar_end
