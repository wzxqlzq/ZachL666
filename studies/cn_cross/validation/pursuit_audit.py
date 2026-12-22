"""Rebuild an independent sleeve from quotes, signals, cash and entitlements."""

from collections import defaultdict
from math import fsum, isfinite

from studies.cn_cross.validation.front_audit import _Layer, _Trade, _ex, _lots
from studies.cn_cross.validation.split_audit import _match


def _ticket(equity, initial, cash, price, n, position, policy):
    """Compute independent lot ceilings before taking their minimum."""
    affordable = _lots(cash, price * (1 + policy["fee"]))
    if policy["legacy"]:
        # Simulator.adjust uses an ex-date distance and the original risk.
        assert position == 0
        distance = 2 * n
        target = _lots(initial * 0.01, distance)
        return (
            min(target, affordable),
            target,
            initial,
            distance,
            max(0.0, price - distance),
        )
    risk = policy["risks"][position]
    cap = policy["caps"][position]
    sizing = policy.get("sizing", policy["stops"])[position] * n
    stop = max(0.0, price - policy["stops"][position] * n)
    base = min(initial, equity) if policy["anchor"] else equity
    by_risk = _lots(base * risk, sizing)
    if position == 0:
        by_risk = min(by_risk, _lots(initial * risk, sizing))
    target = min(by_risk, _lots(base * cap, price))
    qty = min(target, affordable)
    return qty, target, base, sizing, stop


def _exit_layers(t, high, close, low, trail, layered):
    t.peak = max(t.peak, high)
    if trail:
        t.trail = max(t.trail, (1 - trail) * t.peak)
        generic = close <= t.trail
    else:
        generic = close < low
    if generic or close <= t.live[1].stop or (not layered and close <= t.common):
        return set(t.live)
    return {j for j, leg in t.live.items() if layered and close <= leg.stop}


def audit(v, k, policy, pool, daily, fills):
    """Rebuild executable tickets from quotes before matching any reported fills."""
    assert __debug__ and k
    rate, slip = policy["fee"], policy["slip"]
    step, trail = policy["step"], policy["trail"]
    legacy = policy["legacy"]
    assert 0 <= rate < 1 and 0 <= slip < 1 and 0 <= trail < 1
    assert isfinite(policy["initial"]) and policy["initial"] > 0
    risks, caps, stops = policy["risks"], policy["caps"], policy["stops"]
    sizing = policy.get("sizing", stops)
    assert 1 <= len(risks) == len(caps) == len(stops) == len(sizing) <= 2
    if legacy:
        assert list(stops) == [2] and list(risks) == [0.01]
    if len(stops) == 2:
        assert isfinite(step) and step > 0
    for series in (risks, stops, sizing) if legacy else (risks, caps, stops, sizing):
        assert all(isfinite(x) and x > 0 for x in series)
    assert [r["day"] for r in daily] == v.days[120:]
    by_day = defaultdict(list)
    last = ""
    for x in fills:
        assert x["day"] >= last and v.ix[x["day"]] >= 120
        by_day[x["day"]].append(x)
        last = x["day"]
    held, pending, entries, additions = {}, {}, {}, {}
    ready = getattr(v, "ready", None)
    due = defaultdict(float)
    buys = sells = actions = partials = actual_over = 0
    max_sized = max_actual = max_fund = peak_error = 0.0
    prev = cash = policy["initial"]
    for i, row in enumerate(daily, 120):
        d = row["day"]
        today = by_day[d]
        cursor = 0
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

        for s in sorted(pending):
            t = held[s]
            bar = v.px[s][i]
            if not bar[4] or t.unlock > d:
                continue
            signal, hits = pending.pop(s)
            price = float(bar[0]) * (1 - slip)
            for j in sorted(hits):
                leg = t.live.pop(j)
                assert leg.day < d and cursor < len(today), (s, j, d)
                amount = leg.qty * price
                fee = amount * rate
                _match(
                    today[cursor],
                    "SELL",
                    s,
                    signal,
                    t.entry,
                    j,
                    leg.qty,
                    price,
                    fee,
                    t.n,
                    leg.stop,
                )
                cash += amount - fee
                sells += 1
                cursor += 1
            if t.live:
                assert policy["layered"] and 1 in t.live
                t.blocked = True
                partials += 1
            else:
                del held[s]

        counts = {"offered": 0, "rejected": 0, "add_orders": 0, "add_reject": 0}
        for j, orders in enumerate((entries, additions), 1):
            for s in sorted(orders):
                signal, initial, n = orders[s]
                if s not in pool[i]:
                    del orders[s]
                    continue
                if j == 1 and i in v.events[s]:
                    n *= float(v.events[s][i]["multiplier"])
                    orders[s] = signal, initial, n
                bar = v.px[s][i]
                if not bar[4]:
                    continue
                del orders[s]
                price = float(bar[0]) * (1 + slip)
                if j == 1:
                    assert s not in held
                    counts["offered"] += 1
                else:
                    t = held[s]
                    if t.blocked or price < t.live[1].price:
                        continue
                    assert len(t.live) == 1 and signal == v.days[i - 1]
                    counts["add_orders"] += 1
                qty, target, base, distance, stop = _ticket(
                    prev, initial, cash, price, n, j - 1, policy
                )
                if not qty:
                    counts["rejected" if j == 1 else "add_reject"] += int(target > 0)
                    continue
                if j == 1:
                    t = held[s] = _Trade(d, initial, n)
                assert cursor < len(today) and qty % 100 == 0, (s, j, d, qty)
                cost = qty * price
                fee = cost * rate
                x = today[cursor]
                _match(x, "BUY", s, signal, t.entry, j, qty, price, fee, n, stop)
                assert x.get("requested", target) == target
                assert abs(x.get("capital", base) - base) < 1e-5
                booked = qty * distance / base
                actual = qty * (price - stop) / base
                weight = cost / base
                assert booked <= risks[j - 1] + 1e-12
                if not legacy:
                    assert weight <= caps[j - 1] + 1e-12
                if actual > risks[j - 1] + 1e-12:
                    assert sizing[j - 1] < stops[j - 1]
                    actual_over += 1
                max_sized, max_actual = max(booked, max_sized), max(actual, max_actual)
                max_fund = max(weight, max_fund)
                t.exposure += qty * distance
                t.invested += cost
                if not legacy and policy["anchor"]:
                    assert t.exposure / initial <= fsum(risks[:j]) + 1e-12
                    assert t.invested / initial <= fsum(caps[:j]) + 1e-12
                t.common = max(t.common, stop)
                t.live[j] = _Layer(d, price, qty, stop)
                cash -= cost + fee
                assert cash >= -1e-5
                cursor += 1
                buys += 1
        additions.clear()
        assert cursor == len(today), (d, today[cursor:])
        for field, total in counts.items():
            assert row.get(field, total) == total, (d, field, total, row.get(field))

        values = []
        for s, t in held.items():
            bar = v.px[s][i]
            if bar[4]:
                t.mark = float(bar[3])
                if s not in pending:
                    low = 0.0 if trail else v.levels(s, i)[1]
                    hits = _exit_layers(
                        t, float(bar[1]), t.mark, low, trail, policy["layered"]
                    )
                    if hits:
                        pending[s] = d, hits
                    elif (
                        len(stops) == 2
                        and len(t.live) == 1
                        and not t.blocked
                        and s in pool[i]
                        and t.mark >= t.live[1].price + step * t.n
                    ):
                        additions[s] = d, t.first_equity, t.n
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
        # Use the separately reconciled previous NAV for integer lot boundaries.
        prev = row["nav"]
        for s in pool[i]:
            if s in held or s in entries or not v.px[s][i, 4]:
                continue
            if ready is not None and not ready[s][i]:
                continue
            high, _, n = v.levels(s, i)
            if n > 0 and v.px[s][i, 3] > high:
                entries[s] = d, prev, n
    assert buys + sells == len(fills)
    return dict(
        days=len(daily),
        buys=buys,
        sells=sells,
        actions=actions,
        peak_error=peak_error,
        max_risk=max_sized,
        max_sized_risk=max_sized,
        max_actual_risk=max_actual,
        actual_over=actual_over,
        max_fund=max_fund,
        partials=partials,
    )
