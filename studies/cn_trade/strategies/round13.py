"""Same trade mechanics as 020, with a finite budget schedule for each position."""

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

WEIGHTS = dict(
    E=(5, 5, 5, 5), T=(8, 6, 4, 2), H=(10, 5, 3, 2), K=(12, 4, 2, 2), B=(15, 5), S=(20,)
)
SCHEMES = tuple(t + k for k in WEIGHTS for t in ("U", "L") if t + k != "LS")


def budget(scheme, layer):
    points = WEIGHTS[scheme[1]][layer - 1]
    return points / 2000, points / 100


def size(scheme, layer, origin, prior, n, px, cash, first_cap):
    r, c = budget(scheme, layer)
    e = min(origin, prior)
    risk = e * r / (2 * n)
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
        assert group in SCHEMES
        super().__init__(rule, group, cfg, h, events)
        self.split = group[0] == "L"
        self.count = len(WEIGHTS[group[1]])
        self.model = ExitRule(
            replace(cfg.strategy, risk_per_trade=budget(group, 1)[0]),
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
        risk, capital = budget(self.group, a["layer"])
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
        own = max(0, px - 2 * n)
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
                r["first_cap"] = board(r["origin"] * r["risk"] / (2 * r["N"]))
        for s in sorted(self.stacks):
            if s in bars:
                self.sell(d, s, bars[s].open_price)
        for s in sorted(self.pending, key=lambda s: (self.pending[s]["layer"] > 1, s)):
            r = self.pending[s]
            if r["layer"] == 1 and s not in bars:
                continue
            del self.pending[s]
            self.purchase(s, d, bars[s].open_price if s in bars else None, r)
