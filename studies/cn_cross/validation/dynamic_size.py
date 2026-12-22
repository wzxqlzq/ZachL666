"""Independently replay signals, available cash and heat for the three fixed candidates.

Derive legal residual positions from closing data. Check settlement,
priority and newest layer first, then recompute every buy and its admissible lots.
"""

from collections import defaultdict
from math import floor, fsum, isfinite

from studies.cn_cross.validation.front_audit import _Layer, _Trade, _ex, _lots
from studies.cn_cross.validation.pursuit_audit import _exit_layers, _ticket
from studies.cn_cross.validation.split_audit import _match


def _distance(t, mark):
    return fsum(
        leg.qty * max(0.0, mark - max(t.trail, leg.stop)) for leg in t.live.values()
    )


def _room(prev, budget, used, distance, qty):
    if not budget:
        return qty
    return min(qty, _lots(max(0.0, prev * budget - used), distance))


def _round_down_keep(n, desired):
    """Largest legal residual position at or below the target."""
    if desired >= n:
        return n
    remainder = n % 100
    lots = floor((desired - remainder) / 100)
    return 0 if lots < 1 else 100 * lots + remainder


def _plan(held, exits, nav, p):
    """Compute shares to retain after cap and active heat controls."""
    target = {}
    exposed = {}
    frozen = 0.0
    cap = p["ceiling"]
    for s, t in held.items():
        sizes = {j: x.qty for j, x in t.live.items()}
        if s in exits:
            for j in exits[s][1]:
                del sizes[j]
        n = sum(sizes.values())
        residual = n
        if s not in exits and cap and n * t.mark > cap * nav:
            residual = _round_down_keep(n, nav * (cap - 0.02) / t.mark)
        left = residual
        risk = 0.0
        # Keep oldest shares. Every share already slated for sale is excluded.
        for j in sorted(sizes):
            amt = min(left, sizes[j])
            risk += amt * max(0.0, t.mark - max(t.live[j].stop, t.trail))
            left -= amt
        assert not left
        if s in exits:
            frozen += risk
        else:
            target[s] = (n, residual)
            exposed[s] = risk
    total = fsum(exposed.values())
    ratio = 1.0
    if p["active"] and total and total + frozen > p["budget"] * nav:
        ratio = max(0.0, 0.9 * p["budget"] * nav - frozen) / total
    requests = {}
    for s, (n, residual) in target.items():
        retained = (
            _round_down_keep(residual, residual * ratio) if exposed[s] else residual
        )
        if retained < n:
            requests[s] = (n, n - residual, n - retained)
    return requests


def _scale(q, n, actual):
    if n == actual or not q:
        return q
    sold = (q * actual + n * 100 - 1) // (n * 100) * 100
    return actual if actual - sold < 100 else sold


def _trim_fills(plans, held, v, i):
    for s in sorted(plans):
        t = held[s]
        if t.unlock > v.days[i] or not v.px[s][i, 4]:
            yield None
            continue
        n, c, combined = plans[s]
        actual = sum(x.qty for x in t.live.values())
        cap = _scale(c, n, actual)
        extra = _scale(combined, n, actual) - cap
        # Consume the remaining layers from newest to oldest.
        sizes = {j: x.qty for j, x in t.live.items()}
        for reason, qty in (("cap", cap), ("budget", extra)):
            for j in sorted(sizes, reverse=True):
                q = min(qty, sizes[j])
                if q:
                    yield s, j, q, reason
                    qty -= q
                    sizes[j] -= q
            assert not qty


def audit(v, b):
    """Check all executable buy and stop orders, trim tickets and daily balances."""
    p = b.p
    pool = b.pool
    rate, slip, budget = p["fee"], p["slip"], p["budget"]
    assert __debug__ and 0 <= budget < 1 and 0 <= rate < 1 and 0 <= slip < 1
    assert p["anchor"] and not p["legacy"] and p["trail"] > 0
    assert all(k == 2 for k in p["stops"])
    assert [r["day"] for r in b.daily] == v.days[120:]
    orders = defaultdict(list)
    last = ""
    for x in b.fills:
        assert last <= x["day"] and v.ix[x["day"]] >= 120
        assert x["signal"] < x["day"] and x["qty"] > 0
        last = x["day"]
        orders[last].append(x)
    due = defaultdict(float)
    cash = prev = p["initial"]
    held, entries, adds, exits = {}, {}, {}, {}
    buys = sells = actions = trims = limited = skipped = blocked_days = 0
    max_error = max_heat_error = max_buy_heat = max_layer = max_weight = 0.0
    plans = {}
    unfilled = 0
    ready = getattr(v, "ready", None)
    for i, row in enumerate(b.daily, 120):
        d = row["day"]
        tape = orders[d]
        cur = 0
        for day in sorted(day for day in due if day <= d):
            cash += due.pop(day)
        for s, t in held.items():
            if i in v.events[s]:
                event = v.events[s][i]
                amount = _ex(t, event)
                actions += 1
                if event["payment"] > d:
                    due[event["payment"]] += amount
                else:
                    cash += amount
        # Normal exits have priority and are independently required when tradable.
        for s in sorted(exits):
            t = held[s]
            bar = v.px[s][i]
            if t.unlock > d or not bar[4]:
                continue
            first, hits = exits.pop(s)
            price = float(bar[0]) * (1 - slip)
            for j in sorted(hits):
                leg = t.live.pop(j)
                assert leg.day < d and cur < len(tape)
                fee = leg.qty * price * rate
                x = tape[cur]
                assert x["reason"] not in ("cap", "budget")
                _match(
                    x, "SELL", s, first, t.entry, j, leg.qty, price, fee, t.n, leg.stop
                )
                cash += leg.qty * price - fee
                sells += 1
                cur += 1
            if t.live:
                assert 1 in t.live
                t.blocked = True
            else:
                del held[s]
        for plan in _trim_fills(plans, held, v, i):
            if plan is None:
                unfilled += 1
                continue
            assert cur < len(tape), (d, plan)
            assert plan == tuple(
                tape[cur][k] for k in ("symbol", "layer", "qty", "reason")
            ), (d, plan, tape[cur])
            x = tape[cur]
            s, j, q = x["symbol"], x["layer"], x["qty"]
            t = held[s]
            assert x["reason"] in ("cap", "budget") and x["signal"] == v.days[i - 1]
            assert t.unlock <= d and v.px[s][i, 4] and j == max(t.live)
            leg = t.live[j]
            assert leg.day < d and 0 < q <= leg.qty and int(q) == q
            price = float(v.px[s][i, 0]) * (1 - slip)
            fee = q * price * rate
            _match(
                x, "SELL", s, v.days[i - 1], t.entry, j, q, price, fee, t.n, leg.stop
            )
            cash += q * price - fee
            leg.qty -= q
            t.blocked = True
            if not leg.qty:
                del t.live[j]
            if not t.live:
                del held[s]
            trims += 1
            sells += 1
            cur += 1
        # Reserve all open positions to their effective stop using information
        # already available at the open. Newly purchased lots consume 2N.
        used = fsum(
            _distance(t, float(v.px[s][i, 0]) if v.px[s][i, 4] else t.mark)
            for s, t in held.items()
        )
        if budget and used > prev * budget:
            blocked_days += 1
        counts = {"offered": 0, "rejected": 0, "add_orders": 0, "add_reject": 0}
        for j, requests in enumerate((entries, adds), 1):
            for s in sorted(requests):
                signal, initial, n = requests[s]
                if s not in pool[i]:
                    del requests[s]
                    continue
                if j == 1 and i in v.events[s]:
                    n *= float(v.events[s][i]["multiplier"])
                    requests[s] = signal, initial, n
                if not v.px[s][i, 4]:
                    continue
                del requests[s]
                price = float(v.px[s][i, 0]) * (1 + slip)
                if j == 1:
                    assert s not in held
                    counts["offered"] += 1
                else:
                    t = held.get(s)
                    if not t or t.blocked or price < t.live[1].price:
                        continue
                    assert len(t.live) == 1 and signal == v.days[i - 1]
                    counts["add_orders"] += 1
                available, target, base, distance, stop = _ticket(
                    prev, initial, cash, price, n, j - 1, p
                )
                q = _room(prev, budget, used, distance, available)
                limited += int(q < available)
                skipped += int(not q and available > 0)
                if not q:
                    counts["rejected" if j == 1 else "add_reject"] += int(target > 0)
                    continue
                if j == 1:
                    t = held[s] = _Trade(d, initial, n)
                cost = q * price
                fee = cost * rate
                assert cur < len(tape), (d, s, "missing", j, q, used)
                x = tape[cur]
                _match(x, "BUY", s, signal, t.entry, j, q, price, fee, n, stop)
                assert abs(x["capital"] - base) < 1e-5 and q % 100 == 0
                assert cost <= p["caps"][j - 1] * base + 1e-5
                assert q * distance <= p["risks"][j - 1] * base + 1e-5
                used += q * distance
                assert not budget or used <= prev * budget + 1e-5
                max_buy_heat = max(max_buy_heat, used / prev)
                max_layer = max(max_layer, q * distance / base)
                max_weight = max(max_weight, cost / base)
                cash -= cost + fee
                assert cash >= -1e-5
                t.live[j] = _Layer(d, price, q, stop)
                buys += 1
                cur += 1
        adds.clear()
        assert cur == len(tape), (d, tape[cur:])
        for key, value in counts.items():
            assert row.get(key, value) == value, (d, key, value, row.get(key))

        amounts = {}
        for s, t in held.items():
            bar = v.px[s][i]
            if bar[4]:
                t.mark = float(bar[3])
                if s not in exits:
                    hit = _exit_layers(
                        t, float(bar[1]), t.mark, 0.0, p["trail"], p["layered"]
                    )
                    if hit:
                        exits[s] = d, hit
                    elif (
                        len(p["caps"]) == 2
                        and not t.blocked
                        and len(t.live) == 1
                        and s in pool[i]
                        and t.mark >= t.live[1].price + p["step"] * t.n
                    ):
                        adds[s] = d, t.first_equity, t.n
            amounts[s] = t.mark * sum(leg.qty for leg in t.live.values())
        mv = fsum(amounts.values())
        rec = fsum(due.values())
        nav = cash + mv + rec
        assert isfinite(nav) and nav > 0 and len(amounts) == row["names"]
        error = max(
            abs(cash - row["cash"]),
            abs(mv - row["mv"]),
            abs(rec - row["receivable"]),
            abs(nav - row["nav"]),
        )
        assert error < 1e-5, (d, cash, mv, rec, nav, row)
        max_error = max(max_error, error)
        weight = max(amounts.values(), default=0.0) / nav
        assert abs(row["peak"] - weight) < 1e-10
        heat = fsum(_distance(t, t.mark) for t in held.values()) / nav
        assert abs(heat - row["heat"]) < 1e-10, (d, heat, row["heat"])
        max_heat_error = max(max_heat_error, abs(heat - row["heat"]))
        if hasattr(b, "marked"):
            ledger = b.marked[i - 120]
            assert ledger.keys() == amounts.keys()
            assert all(abs(ledger[s] - a) < 1e-5 for s, a in amounts.items())
        plans = _plan(held, exits, row["nav"], p)
        for s in plans:
            adds.pop(s, None)
        prev = row["nav"]
        for s in pool[i]:
            if s in held or s in entries or not v.px[s][i, 4]:
                continue
            if ready is not None and not ready[s][i]:
                continue
            high, _, n = v.levels(s, i)
            if n > 0 and v.px[s][i, 3] > high:
                entries[s] = d, prev, n
    assert buys + sells == len(b.fills)
    assert limited == getattr(b, "cuts", limited)
    assert skipped == getattr(b, "skips", skipped)
    assert unfilled == getattr(b, "unfilled", unfilled)
    return dict(
        days=len(b.daily),
        buys=buys,
        sells=sells,
        actions=actions,
        trims=trims,
        max_error=max_error,
        max_heat_error=max_heat_error,
        max_buy_heat=max_buy_heat,
        max_risk=max_layer,
        max_fund=max_weight,
        budget_cuts=limited,
        budget_skips=skipped,
        open_above=blocked_days,
    )
