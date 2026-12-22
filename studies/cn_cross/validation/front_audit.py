"""Reconstruct per-layer exits, marked equity and cash from fills and frozen quotes."""

from collections import defaultdict
from dataclasses import dataclass, field
from math import floor, fsum

from studies.cn_cross.experiments.drawdown import INITIAL
from studies.cn_cross.validation.refill import bonus, dividend


@dataclass
class _Layer:
    day: str
    price: float
    qty: int
    stop: float


@dataclass
class _Trade:
    entry: str
    first_equity: float
    n: float
    live: dict = field(default_factory=dict)
    blocked: bool = False
    mark: float = 0.0
    peak: float = 0.0
    trail: float = 0.0
    common: float = 0.0
    unlock: str = ""
    invested: float = 0.0
    exposure: float = 0.0


def _apportion(shares, extra):
    """Split only the incremental integer shares by largest remainder, oldest first."""
    total = sum(shares.values())
    result = {j: n * extra // total for j, n in shares.items()}
    order = sorted(shares, key=lambda j: (-(shares[j] * extra % total), j))
    for j in order[: extra - sum(result.values())]:
        result[j] += 1
    assert sum(result.values()) == extra
    return result


def _ex(trade, event):
    assert not float(event["rights"])
    pre = {j: leg.qty for j, leg in trade.live.items()}
    n = sum(pre.values())
    extra = bonus(n, event)
    if extra and event["listing"]:
        trade.unlock = max(trade.unlock, event["listing"])
    split = _apportion(pre, extra)
    factor = float(event["multiplier"])
    for j, leg in trade.live.items():
        leg.qty += split[j]
        leg.stop = round(leg.stop * factor, 10)
    for attr in ("mark", "peak", "trail", "common"):
        setattr(trade, attr, round(getattr(trade, attr) * factor, 10))
    trade.blocked = True
    return dividend(n, event)


def _exits(t, high, close, low, trail, layered):
    t.peak = max(t.peak, high)
    t.trail = max(t.trail, 0.9 * t.peak)
    generic = (close <= t.trail) if trail else (close < low)
    if generic or close <= t.live[1].stop or (not layered and close <= t.common):
        return set(t.live)
    if not layered:
        return set()
    return {j for j, living in t.live.items() if close <= living.stop}


def _lots(amount, price):
    return floor(amount / price / 100) * 100


def _priority(x):
    return (0 if x["side"] == "SELL" else 1 if x["layer"] == 1 else 2, x["symbol"])


def audit(v, k, policy, pool, daily, fills):
    """Verify all filled buys and independently require all executable sells."""
    assert __debug__ and k in "ABCDEF"
    risks, caps = policy["risks"], policy["caps"]
    assert 1 <= len(risks) == len(caps) <= 4
    assert [r["day"] for r in daily] == v.days[120:]
    by_day = defaultdict(list)
    last = ""
    for x in fills:
        assert x["day"] >= last and x["day"] in v.ix and v.ix[x["day"]] >= 120
        by_day[x["day"]].append(x)
        last = x["day"]
    held = {}
    pending = {}
    due = defaultdict(float)
    navs = {r["day"]: r["nav"] for r in daily}
    buys = sells = actions = partials = 0
    max_risk = max_fund = peak_error = 0.0
    prev = cash = INITIAL
    for i, row in enumerate(daily, 120):
        d = row["day"]
        for pay in sorted(day for day in due if day <= d):
            cash += due.pop(pay)
        for s, t in held.items():
            if i not in v.events[s]:
                continue
            action = v.events[s][i]
            amount = _ex(t, action)
            actions += 1
            if action["payment"] > d:
                due[action["payment"]] += amount
            else:
                cash += amount
        expected = {}
        for s, (signal, layers) in pending.items():
            if v.px[s][i, 4] and held[s].unlock <= d:
                for j in layers:
                    expected[s, j] = signal
        today = by_day[d]
        assert list(map(_priority, today)) == sorted(map(_priority, today)), d
        bought = set()
        sold = set()
        for x in today:
            s, j = x["symbol"], x["layer"]
            q = x["qty"]
            sig = x["signal"]
            a = v.ix[sig]
            raw = v.px[s]
            assert 120 <= a < i and raw[a, 4] and raw[i, 4], (d, s, sig)
            assert q == int(q) and q > 0 and x["side"] in ("BUY", "SELL")
            buy = x["side"] == "BUY"
            px = float(raw[i, 0]) * (1.0005 if buy else 0.9995)
            cost = q * px
            fee = cost * 0.0005
            assert abs(x["price"] - px) < 1e-8 and abs(x["fee"] - fee) < 1e-6
            if not buy:
                assert expected.pop((s, j), None) == sig, (d, s, j, sig, pending.get(s))
                t = held[s]
                leg = t.live.pop(j)
                assert leg.day < d and q == leg.qty and x["entry"] == t.entry
                cash += cost - fee
                sells += 1
                sold.add(s)
                if not t.live:
                    del held[s]
                continue
            assert s not in bought and s not in sold and s not in pending
            assert (
                1 <= j <= len(risks) and q % 100 == 0 and s in pool[i] and s in pool[a]
            )
            bought.add(s)
            if j == 1:
                assert s not in held and x["entry"] == d
                assert not raw[a + 1 : i, 4].any() and all(
                    s in pool[z] for z in range(a + 1, i)
                )
                high, _, n = v.levels(s, a)
                assert raw[a, 3] > high and n > 0
                for z in range(a + 1, i + 1):
                    if z in v.events[s]:
                        n *= float(v.events[s][z]["multiplier"])
                t = held[s] = _Trade(d, navs[sig], n)
            else:
                t = held[s]
                assert not t.blocked and j == len(t.live) + 1 and i == a + 1
                assert t.entry == x["entry"] and t.live[j - 1].day <= sig
                last_px = t.live[j - 1].price
                assert px >= last_px and raw[a, 3] >= last_px + 0.5 * t.n
            assert abs(x["atr"] - t.n) < 1e-8
            stop = max(0.0, px - 2 * t.n)
            assert abs(x["stop"] - stop) < 1e-8
            e = min(prev, t.first_equity) if policy["anchor"] else prev
            budget = risks[j - 1]
            cap = caps[j - 1]
            permitted = min(
                _lots(e * budget, 2 * t.n), _lots(e * cap, px), _lots(cash, px * 1.0005)
            )
            if j == 1:
                permitted = min(permitted, _lots(t.first_equity * budget, 2 * t.n))
            assert q == permitted, (d, s, j, q, permitted)
            r = q * 2 * t.n / e
            w = cost / e
            assert r <= budget + 1e-12 and w <= cap + 1e-12
            max_risk = max(max_risk, r)
            max_fund = max(max_fund, w)
            t.invested += cost
            t.exposure += q * 2 * t.n
            if policy["anchor"]:
                assert t.exposure / t.first_equity <= fsum(risks[:j]) + 1e-12
                assert t.invested / t.first_equity <= fsum(caps[:j]) + 1e-12
            t.common = max(t.common, stop)
            t.live[j] = _Layer(d, px, q, stop)
            cash -= cost + fee
            assert cash >= -1e-5
            buys += 1
        assert not expected, (d, expected)
        for s in sold:
            del pending[s]
            if s in held:
                assert policy["layered"] and 1 in held[s].live
                held[s].blocked = True
                partials += 1
        values = []
        for s, t in held.items():
            bar = v.px[s][i]
            if bar[4]:
                t.mark = float(bar[3])
                if s not in pending:
                    low = v.levels(s, i)[1] if k in "ACE" else 0.0
                    hits = _exits(
                        t, float(bar[1]), t.mark, low, k in "BDF", policy["layered"]
                    )
                    if hits:
                        pending[s] = d, hits
            values.append(t.mark * sum(leg.qty for leg in t.live.values()))
        mv = fsum(values)
        receivable = fsum(due.values())
        nav = cash + mv + receivable
        assert row["names"] == len(held) and nav > 0 and row["cash"] >= -1e-5
        effective = mv * mv / fsum(x * x for x in values) if mv else 0.0
        assert abs(row["effective"] - effective) < 1e-8
        assert abs(row["largest"] - max(values, default=0.0) / nav) < 1e-8
        error = max(
            abs(cash - row["cash"]),
            abs(mv - row["mv"]),
            abs(nav - row["nav"]),
            abs(receivable - row["receivable"]),
        )
        assert error < 1e-5, (d, error, cash, mv, receivable, nav, row)
        peak_error = max(error, peak_error)
        prev = row["nav"]
    assert buys + sells == len(fills)
    return dict(
        days=len(daily),
        buys=buys,
        sells=sells,
        actions=actions,
        peak_error=peak_error,
        max_risk=max_risk,
        max_fund=max_fund,
        partials=partials,
    )
