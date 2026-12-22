"""Two independent layer budgets. Keep the ATR unit separate from both stop multiples."""

from dataclasses import replace
from studies.cn_trade.strategies.round12 import (
    Book as Previous,
    EXITS,
    Stack,
    Lot,
    FEE,
    board,
)
from studies.cn_trade.strategies.round2 import ExitRule
from vnpy_research.portfolio import Position


BASE = "G111101"
SCHEMES = (
    BASE,
    "G011101",
    "G101101",
    "G110101",
    "G111001",
    "G111111",
    "G111100",
    "G111110",
    "G000000",
    "G101110",
    "LB",
)
DIAGNOSTICS = {"D32": "G111111", "D21": "G111100", "D31": "G111110"}


def terms(scheme):
    real = DIAGNOSTICS.get(scheme, scheme)
    if real == "LB":
        return (0.15, 0.05, 0.0075, 0.0025, 2, 2)
    assert real in SCHEMES
    choices = (
        (0.12, 0.18),
        (0.02, 0.05),
        (0.0035, 0.0075),
        (0.001, 0.0025),
        (2, 3),
        (1, 2),
    )
    return tuple(pair[int(bit)] for pair, bit in zip(choices, real[1:], strict=True))


def budget(scheme, layer):
    assert layer in (1, 2)
    i = layer - 1
    a = terms(scheme)
    k = a[4 + i]
    return a[2 + i], a[i], k, 2 if scheme in DIAGNOSTICS else k


def size(scheme, layer, origin, prior, n, px, cash, first_cap):
    r, c, _, denom = budget(scheme, layer)
    e = min(origin, prior)
    risk = e * r / (denom * n)
    funding = e * c / px
    affordable = cash / (px * 1.0005)
    limits = {"risk": risk, "funding": funding}
    if layer == 1:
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


class Book(Previous):
    def __init__(self, rule, group, cfg, h, events):
        assert group in SCHEMES or group in DIAGNOSTICS
        super().__init__(rule, group, cfg, h, events)
        self.split = True
        self.count = 2
        self.model = ExitRule(
            replace(
                cfg.strategy,
                risk_per_trade=budget(group, 1)[0],
                stop_atr_multiple=budget(group, 1)[3],
            ),
            EXITS[rule],
            events,
            5,
        )
        self.origins = {}

    def request(self, d, s, c, sig=None):
        if sig is None and len(self.stacks[s].lots) >= self.count:
            return
        super().request(d, s, c, sig)
        a = self.pending[s]
        risk, capital, k, denom = budget(self.group, a["layer"])
        if sig:
            # Round 12 stored half the stop distance. Here N is always the signal ATR.
            a["N"] = sig.atr
            assert sig.requested == board(self.e * risk / (denom * sig.atr))
        a.update(k=k, denom=denom)
        a.update(
            origin=self.e if sig else self.origins[s],
            prior=None,
            risk=risk,
            capital=capital,
        )

    def purchase(self, s, d, op, r):
        first = r["layer"] == 1
        st = self.stacks.get(s)
        a = self.a
        n = r["N"]
        r.update(
            date=d,
            prior=self.e,
            E=min(r["origin"], self.e),
            open_price=op,
            cash_before=a.cash,
            cash_after=a.cash,
        )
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
        r.update(
            size(
                self.group,
                r["layer"],
                r["origin"],
                self.e,
                n,
                px,
                a.cash,
                r["first_cap"],
            )
        )
        q = r["shares"]
        if not q:
            r["status"] = "no_cash" if r["requested"] else "below_lot"
            return
        cost = q * px
        fee = cost * FEE
        a.cash = max(0.0, a.cash - cost - fee)
        own = px - r["k"] * n
        assert own > 0
        if first:
            assert st is None
            self.origins[s] = r["origin"]
            st = self.stacks[s] = Stack(d, n, r["first_cap"], q, px)
            a.positions[s] = Position(s, q, self.stamp, px, fee, own)
            a.marks[s] = px
            r.update(entry=d, first_filled=q)
        else:
            assert not st.reduced and not st.blocked and len(st.lots) == r["layer"] - 1
            p = a.positions[s]
            r["stop_before"] = p.stop
            p.shares += q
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
                r.update(
                    date=d, status="left_pool", prior=self.e, E=min(self.e, r["origin"])
                )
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
                r["first_cap"] = board(r["origin"] * r["risk"] / (r["denom"] * r["N"]))
        for s in sorted(self.stacks):
            if s in bars:
                self.sell(d, s, bars[s].open_price)
        for s in sorted(self.pending, key=lambda s: (self.pending[s]["layer"] > 1, s)):
            r = self.pending[s]
            if r["layer"] == 1 and s not in bars:
                continue
            del self.pending[s]
            self.purchase(s, d, bars[s].open_price if s in bars else None, r)
