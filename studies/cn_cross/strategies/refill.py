"""Single completion of a cash-limited buy. Public order matching stays unchanged."""

from dataclasses import dataclass
from datetime import date
from math import floor

from vnpy_research.engine import Result
from vnpy_research.execution import Simulator
from vnpy_research.portfolio import Account, Entitlements
from vnpy_research.strategies import Context, Turtle
from studies.cn_cross.strategies.exit import TenPercent

MODES = ("base", "refill", "first", "ready")
CASES = "ABCDEF"


@dataclass
class Original:
    entry: date
    target: int
    filled: int
    price: float
    stop: float
    risk: float
    expired: bool = False
    added: bool = False

    @property
    def capacity(self):
        return max(0.0, self.risk - self.filled * (self.price - self.stop))

    def quote(self, fill, cash):
        risk_qty = floor(self.capacity / (fill - self.stop) / 100) * 100
        cash_qty = floor(cash / (fill * 1.0005) / 100) * 100
        qty = min(self.target - self.filled, risk_qty, cash_qty)
        return qty, risk_qty, cash_qty

    def eligible(self, mode, close, prior):
        return (
            mode not in ("base", "rank")
            and not self.expired
            and not self.added
            and self.target > self.filled
            and close >= self.price
            and (mode == "ready" or close > max(b.high_price for b in prior[-55:]))
        )


class Refill:
    def __init__(self, cfg, h, schedule, events, case, mode, ranks=None):
        self.ranks = ranks
        assert (ranks is not None) == (mode in ("rank", "both"))
        self.h, self.schedule, self.mode = h, schedule, mode
        (self.market,) = cfg.markets
        self.a = Account(self.market.initial_cash)
        self.book = Entitlements(self.a, h.actions)
        self.b = Simulator(self.market, self.a)
        self.model = (
            Turtle(cfg.strategy) if case in "ACE" else TenPercent(cfg.strategy, events)
        )
        self.pool = set()
        self.ended = set()
        self.original = {}
        self.waiting = {}
        self.signals = []
        self.log = []

    def new_ticket(self, d, sig, order):
        return Original(
            d, order.requested, order.filled, order.fill_price, order.stop, sig.risk
        )

    def eligible_symbol(self, symbol):
        return symbol in self.pool

    def attempt(self, now, bars):
        a = self.a
        for s in sorted(self.waiting):
            day, close, prior = self.waiting[s]
            ticket = self.original[s]
            pos = a.positions[s]
            assert not ticket.added and pos.entry_time.date() < now.date()
            fill = risk_qty = cash_qty = None
            qty = 0
            cash = a.cash
            if ticket.expired:
                why = "ex"
            elif s not in self.pool:
                why = "left_pool"
            elif s not in bars:
                why = "no_quote"
            else:
                fill = bars[s].open_price * 1.0005
                if fill < ticket.price:
                    why = "price"
                else:
                    qty, risk_qty, cash_qty = ticket.quote(fill, cash)
                    why = "filled" if qty else ("risk" if not risk_qty else "cash")
            fee = 0
            if qty:
                assert (
                    pos.shares == pos.entry_shares == ticket.filled
                    and pos.stop == ticket.stop
                )
                assert qty + ticket.filled <= ticket.target
                assert qty * (fill - ticket.stop) <= ticket.capacity + 1e-6
                amount = qty * fill
                fee = amount * 0.0005
                a.cash = max(0.0, a.cash - amount - fee)
                pos.entry_price = (pos.entry_price * pos.entry_shares + amount) / (
                    pos.entry_shares + qty
                )
                pos.shares += qty
                pos.entry_shares += qty
                pos.entry_fee += fee
                ticket.added = True
            self.log.append(
                dict(
                    symbol=s,
                    entry=ticket.entry,
                    signal=day,
                    day=now.date(),
                    close=close,
                    high=prior,
                    target=ticket.target,
                    initial=ticket.filled,
                    first_price=ticket.price,
                    stop=ticket.stop,
                    budget=ticket.risk,
                    capacity=ticket.capacity,
                    cash=cash,
                    fill=fill,
                    risk_qty=risk_qty,
                    cash_qty=cash_qty,
                    qty=qty,
                    fee=fee,
                    reason=why,
                )
            )
        self.waiting.clear()

    def step(self, d, quotes, past):
        h, a, b = self.h, self.a, self.b
        (slot,) = h.sessions[d]
        now = slot.start
        if d in self.schedule:
            self.pool = set(self.schedule[d].symbols) - self.ended
            b.cancel_unselected(self.pool, now)
        a.pay_dividends(d, h.dividends)
        a.distribute(d, h.liquidations.get(d, {}))
        self.book.open(d)
        ended = h.terminals.get(d, set())
        assert not ended.intersection(a.positions)
        self.ended.update(ended)
        self.pool.difference_update(ended)
        for s in ended & b.pending.keys():
            _, o = b.pending.pop(s)
            o.status, o.reason, o.time = "CANCELLED", "terminal", now
        a.settle(now, h.settlements.get(d, {}), self.market.terminal_policy)
        for action in h.actions.get(d, []):
            b.adjust(action)
            if action.symbol in self.original:
                self.original[action.symbol].expired = True
        syms = sorted((self.pool | a.positions.keys()) - self.ended)
        bars = {s: quotes[s] for s in syms if s in quotes}
        sells = {s for s, (sig, _) in b.pending.items() if sig.side == "SELL"}
        assert not sells.intersection(self.waiting)
        b.on_open(now, {s: bar.open_price for s, bar in bars.items() if s in sells})
        for s in sells - a.positions.keys():
            del self.original[s]
        pending = dict(b.pending)
        if self.mode == "first":
            self.attempt(now, bars)
        prices = {s: bar.open_price for s, bar in bars.items() if s not in sells}
        if self.ranks is None:
            b.on_open(now, prices)
        else:

            def rank(s):
                signal = pending[s][0]
                assert signal.side == "BUY"
                return self.ranks[signal.time.date().isoformat()][s], s

            for s in sorted(prices.keys() & pending.keys(), key=rank):
                b.on_open(now, {s: prices[s]})
        for s, (sig, o) in pending.items():
            if sig.side == "BUY" and o.status == "FILLED":
                assert s not in self.original and self.market.lots[s] == 100
                self.original[s] = self.new_ticket(d, sig, o)
        if self.mode != "first":
            self.attempt(now, bars)
        assert self.original.keys() == a.positions.keys()
        a.marks.update({s: bar.close_price for s, bar in bars.items()})
        a.record(slot.end, set(bars))
        a.curve[-1]["close_only"] = ""
        equity = a.equity
        for s, bar in bars.items():
            pos = a.positions.get(s)
            if s in b.pending or (not pos and s not in self.pool):
                continue
            ctx = Context(
                bar,
                slot.end,
                past[s],
                equity,
                self.market.lots[s],
                pos.shares if pos else 0,
                pos.stop if pos else 0,
            )
            sig = self.model.on_bar(ctx)
            if sig:
                self.signals.append(sig)
                b.submit(sig)
            elif (
                pos
                and self.eligible_symbol(s)
                and not (
                    self.mode == "skip"
                    and s == "600025.SSE"
                    and self.original[s].entry == date(2023, 9, 15)
                )
                and self.original[s].eligible(self.mode, bar.close_price, past[s])
            ):
                self.waiting[s] = (
                    d,
                    bar.close_price,
                    max(v.high_price for v in past[s][-55:]),
                )
        self.book.close(d)

    def finish(self):
        self.b.finish()
        self.a.trades.extend(
            pos.trade(self.a.marks[s]) for s, pos in self.a.positions.items()
        )
        return Result(self.market, self.a, self.signals, self.b.orders)
