"""Independent first and add-on budgets, quantity multipliers and exit stops."""

from math import floor
from itertools import product
from vnpy_research.portfolio import Position
from studies.cn_cross.strategies.front import Book, Leg, Trade, policy
from studies.cn_cross.experiments.shape import shape


def grid(caps, risks, stops, layered=True, **kw):
    return dict(caps=caps, risks=risks, stops=stops, layered=layered, anchor=True, **kw)


LEVELS = ((0.12, 0.18), (0.02, 0.05), (0.0035, 0.0075), (0.001, 0.0025), (2, 3), (1, 2))
G = {}
for bits in product((0, 1), repeat=6):
    p = [v[b] for b, v in zip(bits, LEVELS, strict=True)]
    G["G" + "".join(map(str, bits))] = grid(p[:2], p[2:4], p[4:])
SINGLE = {}
for m, p in G.items():
    SINGLE["N" + m[1::2]] = grid(p["caps"][:1], p["risks"][:1], p["stops"][:1], False)
EXTRA = {}
DIAG = {}
for label, source in {
    "P": policy("LB"),
    "H": shape("L218"),
    "M": grid([0.15, 0.05], [0.005, 0.005], [2, 2]),
}.items():
    for k, j in product((2, 3), (1, 2)):
        key = label + str(k) + str(j)
        EXTRA[key] = dict(source, stops=[k, j])
        if label != "M":
            EXTRA["U" + key] = dict(EXTRA[key], layered=False)
            if (k, j) != (2, 2):
                DIAG["X" + key] = dict(EXTRA[key], sizing=[2, 2])
EXTRA["US"] = dict(policy("US"), stops=[2])
EXTRA["FLB"] = dict(policy("FLB"), stops=[2, 2])
MODES = {**G, **SINGLE, **EXTRA, **DIAG}
CONTROL = {
    "P22": ("020", "LB"),
    "UP22": ("020", "UB"),
    "H22": ("021", "L218"),
    "UH22": ("021", "U218"),
    "US": ("020", "US"),
    "FLB": ("020", "FLB"),
}
assert len(MODES) == 100 and len(SINGLE) == 8


def size(plan, j, n, px, cash, prev, first):
    e = min(prev, first) if plan["anchor"] else prev
    w = plan["caps"][j]
    r = plan["risks"][j]
    dist = plan.get("sizing", plan["stops"])[j] * n
    maximum = min(e * w / px, e * r / dist)
    if not j:
        maximum = min(maximum, first * r / dist)
    desired = floor(maximum / 100) * 100
    actual = min(desired, floor(cash / (px * 1.0005) / 100) * 100)
    return actual, desired, e, "risk" if r * px <= w * dist else "fund"


class SplitBook(Book):
    def __init__(self, h, v, k, mode, pool):
        super().__init__(h, v, k, "UE", pool)
        self.p = MODES[mode]

    def buy(self, s, stamp, day, px, add):
        a = self.account
        if add:
            sig = self.adds[s]
            t = self.trades[s]
            assert not t.blocked and t.layers[-1].price <= px
        else:
            sig, cap, n = self.buys.pop(s)
            t = Trade(day, cap, n)
        j = len(t.layers)
        q, target, e, reason = size(self.p, j, t.n, px, a.cash, self.prev, t.capital)
        if not q:
            return int(target > 0)
        cost = q * px
        fee = cost * 0.0005
        stop = max(0.0, px - self.p["stops"][j] * t.n)
        a.cash = a.cash - cost - fee
        assert a.cash >= -1e-6
        a.cash = max(0.0, a.cash)
        if not add:
            a.positions[s] = Position(s, q, stamp, px, fee, stop)
            self.trades[s] = t
        else:
            a.positions[s].shares += q
        t.layers.append(Leg(day, q, px, stop, -cost - fee))
        t.bought += cost
        t.nominal += q * self.p["stops"][j] * t.n
        self.fills.append(
            dict(
                day=day,
                symbol=s,
                side="BUY",
                entry=t.entry,
                signal=sig,
                layer=j + 1,
                qty=q,
                price=px,
                fee=fee,
                atr=t.n,
                stop=stop,
                reason=reason,
                capital=e,
                requested=target,
            )
        )
        return 0
