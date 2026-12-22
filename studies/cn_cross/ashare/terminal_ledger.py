"""Independently reconcile the A-share opening ledger with raw bars and actions."""

from collections import defaultdict
from math import fsum, isfinite

from studies.cn_cross.validation.refill import bonus, dividend

_TOL = 1e-5
_FEES = ("commission", "stamp", "transfer", "slippage")


def audit(v, daily, orders, schedule, initial=10_000_000):
    """Reconstruct holdings, cash, receivables and NAV without using book state.

    The tape has one aggregate execution per symbol and session. Costs are
    amounts charged separately from the raw opening price. Fee schedules and
    order sizing belong to the execution checks, not this cash reconciliation.
    """
    if not __debug__:
        raise RuntimeError("The ledger audit requires Python assertions")
    days = v.days[120:]
    assert [row["day"] for row in daily] == list(days)
    assert list(days) == sorted(set(days))
    sessions = set(days)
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

        # Apply ex-date rights to overnight holdings before any sale.
        # A deferred dividend remains due even if its stock is sold today.
        for s, old in shares.items():
            event = v.events.get(s, {}).get(i)
            if event is None:
                continue
            assert not float(event.get("rights", 0)), ("unsupported rights", s, d)
            amount = dividend(old, event)
            extra = bonus(old, event)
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
        for s in shares:
            bar = v.px[s][i]
            if bar[4] > 0:
                marks[s] = float(bar[3])
            assert isfinite(marks[s]) and marks[s] > 0, (d, s, "mark")
        mv = fsum(q * marks[s] for s, q in shares.items())
        receivable = fsum(due.values())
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
    assert not frozen
    return dict(days=len(days), fills=fills, actions=actions, max_error=max_error)
