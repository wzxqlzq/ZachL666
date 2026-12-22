"""Study-local open auction for pyramids, after the unchanged broker queue."""

from dataclasses import dataclass, replace
from math import floor
from vnpy_research.engine import Result
from vnpy_research.execution import Simulator
from vnpy_research.portfolio import Account, Entitlements
from vnpy_research.strategies import Context
from studies.cn_trade.strategies.round2 import ExitRule

# Initial risk, interval in frozen N, raise the common stop.
GROUPS = {
    "A": (0.01, 0, False),
    "Half": (0.005, 0, False),
    "C_flat": (0.005, 0.5, False),
    "C": (0.005, 0.5, True),
    "B": (0.01, 0.5, True),
    "D": (0.0025, 0.5, True),
    "E": (0.005, 1, True),
}
EXITS = {"S0": "S0", "F10": "S5"}


@dataclass
class Stack:
    start: object
    n: float
    cap: int
    first: int
    last: float
    layers: int = 1
    blocked: bool = False

    def qualifies(self, close, gap):
        return bool(
            gap
            and self.layers < 4
            and not self.blocked
            and close >= self.last + gap * self.n
        )


def execute(state, pos, acc, op, in_pool, raise_stop):
    if state.blocked:
        return "ex", 0, 0.0, 0.0
    if not in_pool:
        return "left_pool", 0, 0.0, 0.0
    if op is None:
        return "no_quote", 0, 0.0, 0.0
    px = op * 1.0005
    if px < state.last:
        return "gap_down", 0, 0.0, 0.0
    qty = min(state.cap, floor(acc.cash / (px * 1.0005) / 100) * 100)
    if qty <= 0:
        return "no_cash", 0, 0.0, 0.0
    assert state.layers < 4 and pos.entry_shares == pos.shares
    fee = qty * px * 0.0005
    acc.cash = max(0.0, acc.cash - qty * px - fee)
    pos.entry_price = (pos.entry_price * pos.entry_shares + qty * px) / (
        pos.entry_shares + qty
    )
    pos.entry_shares += qty
    pos.shares += qty
    pos.entry_fee += fee
    if raise_stop:
        pos.stop = max(pos.stop, px - 2 * state.n)
    state.last = px
    state.layers += 1
    return "full" if qty == state.cap else "partial", qty, px, fee


class Book:
    def __init__(self, exit_key, group, market, cfg, h, events):
        self.key = exit_key + "_" + group
        self.exit = exit_key
        self.group = group
        risk, self.gap, self.raise_stop = GROUPS[group]
        self.h = h
        self.market = market
        self.model = ExitRule(
            replace(cfg, risk_per_trade=risk), EXITS[exit_key], events, 5
        )
        self.acc = Account(market.initial_cash)
        self.broker = Simulator(market, self.acc)
        self.ent = Entitlements(self.acc, h.actions)
        self.orders = []
        self.stack = {}
        self.pending = {}
        self.signals = []
        self.pool = set()
        self.ended = set()

    def step(self, d, selection, prices, past):
        h = self.h
        acc = self.acc
        broker = self.broker
        slot = h.sessions[d][0]
        if selection is not None:
            self.pool = set(selection.symbols) - self.ended
            broker.cancel_unselected(self.pool, slot.start)
        acc.pay_dividends(d, h.dividends)
        acc.distribute(d, h.liquidations.get(d, {}))
        self.ent.open(d)
        for s in h.terminals.get(d, ()):
            self.ended.add(s)
            self.pool.discard(s)
            if s in broker.pending:
                _, o = broker.pending.pop(s)
                o.status, o.reason, o.time = "CANCELLED", "terminal", slot.start
        acc.settle(slot.start, h.settlements.get(d, {}), self.market.terminal_policy)
        for a in h.actions.get(d, ()):
            broker.adjust(a)
            if a.symbol in self.stack:
                self.stack[a.symbol].blocked = True
        symbols = sorted((self.pool | acc.positions.keys()) - self.ended)
        bars = {s: prices[s] for s in symbols if s in prices}
        queue = list(broker.pending.values())
        broker.on_open(slot.start, {s: b.open_price for s, b in bars.items()})
        for s in list(self.stack):
            if s not in acc.positions:
                self.stack.pop(s)
        for sig, o in queue:
            if o.status == "FILLED" and o.side == "BUY":
                self.stack[o.symbol] = Stack(
                    d, sig.stop_distance / 2, o.requested, o.filled, o.fill_price
                )
        assert self.stack.keys() == acc.positions.keys()
        for s, r in sorted(self.pending.items()):
            r.update(date=d, cash_before=acc.cash)
            if s not in acc.positions:
                r.update(status="terminal", cash_after=acc.cash)
                continue
            p = acc.positions[s]
            op = bars[s].open_price if s in bars else None
            r.update(open_price=op, stop_before=p.stop)
            status, q, px, fee = execute(
                self.stack[s], p, acc, op, s in self.pool, self.raise_stop
            )
            r.update(
                status=status,
                shares=q,
                price=px or None,
                commission=fee,
                stop_after=p.stop,
                cash_after=acc.cash,
            )
        self.pending.clear()
        acc.marks.update({s: b.close_price for s, b in bars.items()})
        acc.record(slot.end, set(bars))
        if h.governed:
            acc.curve[-1]["close_only"] = ""  # Daily-only bars are also executable.
        equity = acc.equity
        for s, b in bars.items():
            if s in broker.pending:
                continue
            p = acc.positions.get(s)
            if not p and s not in self.pool:
                continue
            sig = self.model.on_bar(
                Context(
                    b,
                    slot.end,
                    past[s],
                    equity,
                    self.market.lots[s],
                    p.shares if p else 0,
                    p.stop if p else 0,
                )
            )
            if sig:
                self.signals.append(sig)
                broker.submit(sig)
            elif p and s in self.pool:
                st = self.stack[s]
                if st.qualifies(b.close_price, self.gap):
                    r = dict(
                        case=self.key,
                        exit=self.exit,
                        group=self.group,
                        date=None,
                        symbol=s,
                        shares=0,
                        layer=st.layers + 1,
                        entry=st.start,
                        signal=d,
                        N=st.n,
                        interval=self.gap,
                        requested=st.cap,
                        first_filled=st.first,
                        prev_price=st.last,
                        trigger=st.last + self.gap * st.n,
                        close=b.close_price,
                        open_price=None,
                        price=None,
                        commission=0.0,
                        stop_before=None,
                        stop_after=None,
                        cash_before=None,
                        cash_after=None,
                        status="expired",
                    )
                    self.pending[s] = r
                    self.orders.append(r)
        self.ent.close(d)

    def finish(self):
        self.broker.finish()
        self.acc.trades.extend(
            p.trade(self.acc.marks[s]) for s, p in self.acc.positions.items()
        )
        return Result(self.market, self.acc, self.signals, self.broker.orders)
