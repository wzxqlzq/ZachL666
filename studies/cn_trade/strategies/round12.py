"""Private layer book. The common account still owns cash, marks and corporate actions."""

from dataclasses import dataclass, field, replace
from datetime import date
from math import floor, fsum
from vnpy_research.portfolio import Account, Entitlements, Position
from vnpy_research.strategies import Context
from studies.cn_trade.strategies.round2 import ExitRule

EXITS = {"S0": "S0", "F10": "S5"}
GROUPS = ("C", "Dual", "Layer")
CUTOFF = date(2021, 12, 31)
FEE = 0.0005


def board(x):
    return floor(x / 100) * 100


def size(group, e, n, px, cash, first_cap, first):
    risk = e * 0.005 / (2 * n)
    funding = e * 0.05 / px
    affordable = cash / (px * 1.0005)
    limits = (
        {"first_cap": first_cap} if group == "C" else {"risk": risk, "funding": funding}
    )
    if first:
        limits["first_cap"] = first_cap
    request = board(min(limits.values()))
    limits["cash"] = affordable
    bound = min(limits, key=limits.get)
    return dict(
        risk_cap=board(risk),
        funding_cap=board(funding),
        cash_cap=board(affordable),
        requested=request,
        shares=board(limits[bound]),
        binding=bound,
        atr_pct=n / px,
    )


def allocate(extra, quantities):
    """Allocate whole shares or cents by largest remainder, oldest layer first at ties."""
    total = sum(quantities)
    parts = [extra * q // total for q in quantities]
    ranks = sorted(range(len(parts)), key=lambda i: -(extra * quantities[i] % total))
    for idx in ranks[: extra - sum(parts)]:
        parts[idx] += 1
    return parts


@dataclass
class Lot:
    number: int
    day: date
    qty: int
    cost: float
    stop: float
    div: float = 0.0
    extra_cost: float = 0.0
    before: float = 0.0
    signal: date | None = None
    reason: str = ""

    def net(self, value):
        return value + self.div - self.cost - self.extra_cost


@dataclass
class Stack:
    entry: date
    n: float
    cap: int
    first: int
    last: float
    blocked: bool = False
    reduced: bool = False
    lots: list = field(default_factory=list)

    def can_add(self, c):
        return (
            not (
                self.blocked
                or self.reduced
                or len(self.lots) >= 4
                or any(t.signal for t in self.lots)
            )
            and c >= self.last + 0.5 * self.n
        )

    def rebase(self, multiplier, extra, cash, cost):
        self.blocked = True
        sizes = [t.qty for t in self.lots]
        for t, q, v, k in zip(
            self.lots,
            allocate(extra, sizes),
            allocate(round(cash * 100), sizes),
            allocate(round(cost * 100), sizes),
            strict=True,
        ):
            t.stop = round(t.stop * multiplier, 10)
            t.qty += q
            t.div += v / 100
            t.extra_cost += k / 100

    def exit_signals(self, d, reason, close, split):
        for t in self.lots:
            if not t.signal and (reason or (split and close <= t.stop)):
                t.signal = d
                t.reason = reason or "layer_stop"


class Book:
    def __init__(self, rule, group, cfg, h, events):
        self.name = rule + "_" + group
        self.group = group
        self.rule = rule
        self.split = group == "Layer"
        self.market = cfg.markets[0]
        self.history = h
        self.model = ExitRule(
            replace(cfg.strategy, risk_per_trade=0.005), EXITS[rule], events, 5
        )
        self.a = Account(self.market.initial_cash)
        self.ent = Entitlements(self.a, h.actions)
        self.e = self.a.cash
        self.pool = set()
        self.ended = set()
        self.stacks = {}
        self.pending = {}
        self.buys = []
        self.lots = []
        self.days = []

    def request(self, d, s, c, sig=None):
        first = sig is not None
        st = None if first else self.stacks[s]
        n = sig.stop_distance / 2 if first else st.n
        r = dict(
            case=self.name,
            date=None,
            symbol=s,
            layer=1 if first else len(st.lots) + 1,
            shares=0,
            signal=d,
            entry=None if first else st.entry,
            N=n,
            atr_pct=None,
            E=None,
            signal_equity=self.e,
            signal_request=sig.requested if first else None,
            first_cap=sig.requested if first else st.cap,
            first_filled=None if first else st.first,
            close=c,
            prev_price=None if first else st.last,
            trigger=sig.channel if first else st.last + 0.5 * n,
            open_price=None,
            price=None,
            risk_cap=None,
            funding_cap=None,
            cash_cap=None,
            requested=None,
            binding="",
            cash_before=None,
            cash_after=None,
            commission=0.0,
            stop_before=None,
            stop_after=None,
            layer_stop=None,
            status="expired",
        )
        assert s not in self.pending
        self.buys.append(r)
        self.pending[s] = r

    def purchase(self, s, d, op, r):
        first = r["layer"] == 1
        st = self.stacks.get(s)
        a = self.a
        n = r["N"]
        r.update(date=d, E=self.e, open_price=op, cash_before=a.cash, cash_after=a.cash)
        if not first and st.blocked:
            r["status"] = "ex"
            return
        if s not in self.pool:
            r["status"] = "left_pool"
            return
        if op is None:
            r["status"] = "no_quote"
            return
        px = op * 1.0005
        if not first and px < st.last:
            r["status"] = "gap_down"
            return
        r.update(size(self.group, self.e, n, px, a.cash, r["first_cap"], first))
        q = r["shares"]
        if not q:
            r["status"] = "no_cash" if r["requested"] else "below_lot"
            return
        cost = q * px
        fee = cost * FEE
        a.cash = max(0.0, a.cash - cost - fee)
        own = max(0, px - 2 * n)
        if first:
            assert st is None
            st = self.stacks[s] = Stack(d, n, r["first_cap"], q, px)
            a.positions[s] = Position(s, q, self.stamp, px, fee, own)
            a.marks[s] = px
            r.update(entry=d, first_filled=q)
        else:
            assert not st.reduced and not st.blocked and len(st.lots) == r["layer"] - 1
            p = a.positions[s]
            r["stop_before"] = p.stop
            p.shares += q
            if not self.split:
                p.stop = max(p.stop, own)
            st.last = px
        st.lots.append(Lot(r["layer"], d, q, cost + fee, own))
        r.update(
            price=px,
            commission=fee,
            cash_after=a.cash,
            layer_stop=own,
            stop_after=a.positions[s].stop,
            status="full" if q == r["requested"] else "partial",
        )

    def settle_lot(self, s, t, price, d=None, partial=False):
        st = self.stacks[s]
        commission = t.qty * price * FEE if d else 0.0
        net = t.net(t.qty * price - commission)
        self.lots.append(
            dict(
                case=self.name,
                symbol=s,
                entry=st.entry,
                layer=t.number,
                buy=t.day,
                signal=t.signal,
                exit=d,
                reason=t.reason if d else "open",
                partial=partial,
                shares=t.qty,
                price=price,
                commission=commission,
                cost=t.cost,
                rights=t.extra_cost,
                dividend=t.div,
                layer_stop=t.stop,
                net=net,
                pre=net if d and d <= CUTOFF else t.before,
            )
        )

    def sell(self, d, s, op):
        st = self.stacks[s]
        a = self.a
        pos = a.positions[s]
        targets = [t for t in st.lots if t.signal]
        if not targets or (pos.locked_until and d < pos.locked_until):
            return
        assert all(t.day < d for t in targets)
        q = sum(t.qty for t in targets)
        px = op * 0.9995
        a.cash += q * px - q * px * FEE
        pos.shares -= q
        for t in targets:
            self.settle_lot(s, t, px, d, bool(pos.shares))
        if not pos.shares:
            del a.positions[s], self.stacks[s]
        else:
            assert self.split
            st.reduced = True
            st.lots = [t for t in st.lots if not t.signal]
            assert st.lots[0].number == 1

    def opening(self, d, selection, bars):
        a, h = self.a, self.history
        self.stamp = h.sessions[d][0].start
        if selection:
            self.pool = set(selection.symbols) - self.ended
        self.ended.update(h.terminals.get(d, ()))
        self.pool -= self.ended
        assert not self.ended.intersection(self.stacks)
        for s, r in list(self.pending.items()):
            if r["layer"] == 1 and s not in self.pool:
                r.update(date=d, status="left_pool", E=self.e)
                del self.pending[s]
        # The engine applies dividends, record-date entitlements and listing locks once per stock.
        events = h.actions.get(d, ())
        old = {
            x.symbol: (p.shares, p.dividends, p.rights_cost)
            for x in events
            if (p := a.positions.get(x.symbol))
        }
        self.ent.open(d)
        for x in events:
            s = x.symbol
            if s in self.stacks:
                st = self.stacks[s]
                st.blocked = True
                if st.entry <= x.record:
                    p = a.positions[s]
                    q, v, k = old[s]
                    st.rebase(
                        x.multiplier, p.shares - q, p.dividends - v, p.rights_cost - k
                    )
            elif s in self.pending:
                r = self.pending[s]
                r["N"] *= x.multiplier
                r["first_cap"] = board(r["signal_equity"] * 0.005 / (2 * r["N"]))
        for s in sorted(self.stacks):
            if s in bars:
                self.sell(d, s, bars[s].open_price)
        for s in sorted(self.pending, key=lambda s: (self.pending[s]["layer"] > 1, s)):
            r = self.pending[s]
            if r["layer"] == 1 and s not in bars:
                continue
            del self.pending[s]
            self.purchase(s, d, bars[s].open_price if s in bars else None, r)

    def step(self, d, selection, bars, past):
        self.opening(d, selection, bars)
        a = self.a
        for s in self.stacks:
            if s in bars:
                a.marks[s] = bars[s].close_price
        self.e = a.equity
        mv = a.market_value
        values = sorted(
            (p.shares * a.marks[s] for s, p in a.positions.items()), reverse=True
        )
        self.days.append(
            dict(
                case=self.name,
                date=d,
                cash=a.cash,
                market_value=mv,
                receivable=a.receivable,
                equity=self.e,
                positions=len(values),
                usage=mv / self.e,
                effective=mv**2 / fsum(v * v for v in values) if mv else 0.0,
                top3=sum(values[:3]) / mv if mv else 0.0,
                largest=max(values, default=0) / self.e,
            )
        )
        for s, st in self.stacks.items():
            assert sum(t.qty for t in st.lots) == a.positions[s].shares
            if d == CUTOFF:
                for t in st.lots:
                    t.before = t.net(t.qty * a.marks[s])
        for s in sorted(self.pool | self.stacks.keys()):
            if s not in bars or s in self.pending:
                continue
            b = bars[s]
            st = self.stacks.get(s)
            if st and st.lots[0].signal:
                continue
            p = a.positions.get(s)
            sig = self.model.on_bar(
                Context(
                    b,
                    self.history.sessions[d][0].end,
                    past[s],
                    self.e,
                    self.market.lots[s],
                    p.shares if p else 0,
                    p.stop if p else 0,
                )
            )
            if not st:
                if sig:
                    assert sig.side == "BUY"
                    self.request(d, s, b.close_price, sig)
                continue
            st.exit_signals(d, sig.reason if sig else None, b.close_price, self.split)
            if s in self.pool and st.can_add(b.close_price):
                self.request(d, s, b.close_price)
        self.ent.close(d)

    def finish(self):
        for s, st in self.stacks.items():
            for t in st.lots:
                self.settle_lot(s, t, self.a.marks[s])
        assert (
            abs(self.e - self.market.initial_cash - fsum(x["net"] for x in self.lots))
            < 0.0001
        )
        assert (
            abs(
                next(x["equity"] for x in self.days if x["date"] == CUTOFF)
                - self.market.initial_cash
                - fsum(x["pre"] for x in self.lots)
            )
            < 0.0001
        )
