"""Extend the frozen CN single-entry book for rights issues in random pools."""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from math import fsum, isfinite

from studies.cn_cross.validation.refill import bonus, dividend
from . import terminal_ledger
from .neighbours import PairedBook

_TOL = 1e-5
_FEES = ("commission", "stamp", "transfer", "slippage")


class RightsBook(PairedBook):
    """Keep the parent execution policy and use its Entitlements subscription rules."""

    def settle(self, d, day):
        events = self.market.actions.get(d, ())
        if not any(e.rights and e.symbol in self.trades for e in events):
            return super().settle(d, day)

        # Entitlements already reserved the payment on the subscription date.
        # On ex-date it moves the cost from receivables to the position, updates
        # shares, rebases the mark and locks the position until listing.
        a = self.account
        before = {}
        for e in events:
            if e.symbol in self.trades:
                pos = a.positions[e.symbol]
                before[e.symbol] = pos.shares, pos.dividends, pos.rights_cost
        self.actions.open(d)
        for e in events:
            s = e.symbol
            if s in self.buys:
                sig, capital, n = self.buys[s]
                self.buys[s] = sig, capital, n * e.multiplier
            if s in before:
                pos = a.positions[s]
                qty, div, prior_cost = before[s]
                trade = self.trades[s]
                trade.update(
                    e.multiplier, pos.shares - qty, round((pos.dividends - div) * 100)
                )
                (leg,) = trade.layers
                assert leg.qty == pos.shares
                cost = round(pos.rights_cost - prior_cost, 2)
                leg.net -= cost
                trade.bought += cost

        # Keep terminal handling identical on ex-dates with simultaneous claims.
        for s in self.market.terminals.get(d, set()):
            self.buys.pop(s, None)
            self.sells.pop(s, None)
            if s in self.trades:
                assert s in self.schedule[day]
                self.frozen[s] = self.schedule[day][s]
        for s in self.frozen:
            self.pending.pop(s, None)
            assert (
                s not in self.buys
                and s not in self.sells
                and not self.v.px[s][self.i, 4]
            )


def audit(v, daily, orders, schedule, initial=10_000_000):
    """Rebuild ownership, subscriptions and NAV without using the book's ledger."""
    if not __debug__:
        raise RuntimeError("The ledger audit requires Python assertions")
    days = v.days[120:]
    assert [row["day"] for row in daily] == list(days)
    assert list(days) == sorted(set(days))
    sessions = set(days)
    records, subscriptions = defaultdict(list), defaultdict(list)
    # In the fixed CN release the action file is ordered by symbol and ex-date.
    # Entitlements groups by ex-date before constructing its subscription list.
    by_ex = defaultdict(list)
    for s in sorted(v.events):
        for i, e in sorted(v.events[s].items()):
            by_ex[i].append((s, e))
    observed = {r["day"]: r["holdings"] for r in daily}
    for i, group in by_ex.items():
        for s, e in group:
            if not float(e.get("rights", 0)):
                continue
            if s not in observed.get(e["record"], {}):
                continue
            assert e["record"] < e["subscribe"] <= v.days[i] <= e["listing"]
            assert e["subscribe"] in sessions
            records[e["record"]].append((s, i))
            subscriptions[e["subscribe"]].append((s, i, e))
    if not records:
        result = terminal_ledger.audit(v, daily, orders, schedule, initial)
        return dict(result, rights=0, subscribed=0, paid=0.0)

    owners, prepaid = {}, {}
    rights = subscribed = 0
    payments = []
    tape = defaultdict(list)
    last = ""
    for x in orders:
        d = x["day"]
        assert last <= d and d in sessions, ("order date", last, d)
        tape[d].append(x)
        last = d

    cash = float(initial)
    assert isfinite(cash) and cash > 0
    shares, marks, unlock = {}, {}, {}
    due = defaultdict(float)
    fills = actions = 0
    max_error = 0.0
    frozen = {}
    for i, row in enumerate(daily, 120):
        d = row["day"]
        for pay in sorted(p for p in due if p <= d):
            cash += due.pop(pay)

        # Subscription is all-or-nothing, after due dividends but before
        # today's ex-date credits, terminal proceeds and opening executions.
        for s, ix, event in subscriptions.get(d, ()):
            old = owners[s, ix]
            assert shares[s] == old
            qty = int(Decimal(str(event["rights"])) * old)
            cost = float(
                (Decimal(str(event["price"])) * qty).quantize(
                    Decimal(".01"), rounding=ROUND_HALF_UP
                )
            )
            if qty and cash >= cost:
                prepaid[s, ix] = qty, cost
                cash -= cost
                payments.append(cost)
                subscribed += 1

        # Apply ex-date rights to overnight holdings before any sale.
        # A deferred dividend remains due even if its stock is sold today.
        for s, old in shares.items():
            event = v.events.get(s, {}).get(i)
            if event is None:
                continue
            allotted = 0
            if float(event.get("rights", 0)):
                assert owners.pop((s, i)) == old, (d, s, "record holdings")
                allotted, _ = prepaid.pop((s, i), (0, 0.0))
                rights += 1
            amount = dividend(old, event)
            extra = bonus(old, event) + allotted
            pay = event.get("payment") or d
            if pay > d:
                due[pay] += amount
            else:
                cash += amount
            shares[s] += extra
            if extra and event.get("listing"):
                unlock[s] = max(unlock.get(s, ""), event["listing"])
            marks[s] = round(marks[s] * float(event["multiplier"]), 10)
            actions += 1

        if "free" in row:
            assert abs(cash - row["free"]) <= _TOL, (d, "pre-open cash")
        for s, t in schedule.get(d, {}).items():
            if s in shares:
                frozen[s] = t
        for s in frozen:
            assert not v.px[s][i, 4] and not any(
                x["symbol"] == s for x in tape.get(d, ())
            )
        executed = set()
        bought = False
        for x in tape.get(d, ()):
            s, side = x["symbol"], x["side"]
            qty, px = int(x["qty"]), float(x["price"])
            assert qty == x["qty"] and qty >= 0, (d, s, "quantity")
            if not qty:
                assert px == 0, (d, s, "unfilled price")
                continue
            assert side in ("BUY", "SELL") and x["signal"] < d, (d, s, "signal")
            assert qty <= x["submitted"], (d, s, "overfill")
            assert s not in executed, (d, s, "duplicate or intraday reversal")
            executed.add(s)
            bar = v.px[s][i]
            assert bar[4] > 0 and px > 0 and abs(px - bar[0]) < 1e-8, (
                d,
                s,
                "unavailable or incorrect open",
            )
            charges = [float(x[k]) for k in _FEES]
            assert all(isfinite(a) and a >= 0 for a in charges), (d, s, "cost")
            if side == "SELL":
                assert not bought, (d, s, "sell after buy")
                assert qty <= shares.get(s, 0) and unlock.get(s, "") <= d, (
                    d,
                    s,
                    "insufficient overnight or locked shares",
                )
                shares[s] -= qty
                if not shares[s]:
                    del shares[s], marks[s]
                    unlock.pop(s, None)
                cash += qty * px
            else:
                bought = True
                shares[s] = shares.get(s, 0) + qty
                cash -= qty * px
            cash -= fsum(charges)
            assert cash >= -_TOL, (d, s, "negative cash", cash)
            fills += 1

        for s, t in list(frozen.items()):
            if d == t["settlement"]:
                price = (
                    float(t["ratio"]) * float(t["successor_open"]) if t["ratio"] else 0
                )
                cash += price * shares.pop(s)
                unlock.pop(s, None)
                del marks[s], frozen[s]
        assert shares == row["holdings"], (d, "holdings", shares, row["holdings"])
        for s, ix in records.get(d, ()):
            owners[s, ix] = shares[s]
        for s in shares:
            bar = v.px[s][i]
            if bar[4] > 0:
                marks[s] = float(bar[3])
            assert isfinite(marks[s]) and marks[s] > 0, (d, s, "mark")
        mv = fsum(q * marks[s] for s, q in shares.items())
        receivable = fsum(due.values()) + fsum(cost for _, cost in prepaid.values())
        nav = fsum((cash, mv, receivable))
        assert isfinite(nav) and nav > 0, (d, "NAV", nav)
        for key, expected in (
            ("cash", cash),
            ("mv", mv),
            ("receivable", receivable),
            ("nav", nav),
        ):
            error = abs(expected - float(row[key]))
            assert error <= _TOL, (d, key, expected, row[key])
            max_error = max(max_error, error)
    assert not frozen and not prepaid and not owners
    return dict(
        days=len(days), fills=fills, actions=actions, max_error=max_error,
        rights=rights, subscribed=subscribed, paid=round(fsum(payments), 2),
    )
