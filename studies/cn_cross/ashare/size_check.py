"""Replay pre-auction reservations without sale proceeds, then measure closing weights.

Cuts are sequential, first portfolio heat and then available cash. Their values
are gross at the bid, not estimates of attainable turnover. The effective count
uses invested weights only and is averaged over nonempty sessions.
"""

from collections import defaultdict
from dataclasses import dataclass
from math import fsum
from types import SimpleNamespace
import json

import numpy as np

from studies.cn_cross.ashare.rules import buy_lots, costs, split_lots
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.validation.adaptive_size import _line
from studies.cn_cross.validation.metrics import performance
from studies.cn_cross.validation.refill import Inputs, bonus, dividend

TOL = 1e-5
RATES = {"main": 0.01, "risk08": 0.008, "risk12": 0.012}


@dataclass
class Position:
    qty: int
    mark: float
    floor: float
    high: float = 0.0
    trail: float = 0.0
    pending: bool = False

    def adjust(self, event):
        self.qty += bonus(self.qty, event)
        for key in ("mark", "floor", "high", "trail"):
            setattr(
                self, key, round(getattr(self, key) * float(event["multiplier"]), 10)
            )

    def risk(self):
        return self.qty * max(0.0, self.mark - max(self.floor, self.trail))

    def update(self, bar, draw):
        if bar[4] > 0:
            self.mark = float(bar[3])
            if not self.pending:
                self.high = max(self.high, float(bar[1]))
                self.trail = max(self.trail, self.high * (1 - draw))
                self.pending = self.mark <= max(self.floor, self.trail)


def _reserve(symbol, day, qty, bid, slip):
    charges = fsum(
        costs(symbol, day, "BUY", n, bid)["total"]
        for n in split_lots(symbol, "BUY", qty, day)
    )
    return qty * bid + charges + round(bid * qty * slip, 6)


def _cuts(x, target, room, cash, slip):
    """Check both constraints even when the recorded reason names only one."""
    s, day, bid = x["symbol"], x["day"], x["limit"]
    span = 2 * x["atr"]
    q = x["submitted"]
    assert x["target"] == target, (s, day, target, x["target"])
    allowed = target if room is None else min(target, buy_lots(s, room / span))
    assert 0 <= x["qty"] <= q <= allowed and q == buy_lots(s, q), (day, s, q, allowed)
    reserve = _reserve(s, day, q, bid, slip)
    assert abs(x["reserved"] - reserve) < TOL and reserve <= cash + TOL, (
        day,
        s,
        reserve,
        cash,
    )
    assert abs(x["risk"] - span * q) < TOL
    if q < allowed:
        # The engine starts with a conservative fee estimate before exact fees.
        nxt = max(200, q + 1) if s.startswith("688") else q + 100
        assert (
            max(_reserve(s, day, nxt, bid, slip), nxt * bid * (1 + slip + 0.0005))
            >= cash - TOL
        )
    assert x["reason"] == (
        "cash" if q < allowed else "budget" if allowed < target else "entry"
    )
    return dict(
        requests=1,
        submissions=int(q > 0),
        fills=int(x["qty"] > 0),
        budget_cuts=int(allowed < target),
        cash_cuts=int(q < allowed),
        budget_blocks=int(allowed == 0 < target),
        cash_blocks=int(q == 0 < allowed),
        target_value=target * bid,
        budget_cut_value=(target - allowed) * bid,
        cash_cut_value=(allowed - q) * bid,
        reserved=reserve,
        requested_risk=q * span,
    )


def _target(v, i, x, p, nav, prev):
    s, signal = x["symbol"], x["signal"]
    j = v.ix[signal]
    assert j < i
    # The signal's ATR excludes that session. Roll its price unit forward to auction.
    n = Inputs.levels(v, s, j)[2]
    for k, event in sorted(v.events[s].items()):
        if j < k <= i:
            n *= float(event["multiplier"])
    assert n > 0 and abs(n - x["atr"]) < 1e-9, (s, signal, n, x["atr"])
    base = min(prev, nav[signal])
    funds = p["caps"][0] * base
    if p["gap"] is not None:
        funds = min(funds, prev * (_line(v, s, i - 1, p) - p["gap"]))
    return buy_lots(s, min(funds / x["limit"], base * p["risks"][0] / (2 * n)))


def _weights(held, nav):
    values = sorted(((t.qty * t.mark, s) for s, t in held.items()), reverse=True)
    total = fsum(a for a, _ in values)
    return dict(
        count=len(values),
        gross=total / nav,
        top1=values[0][0] / nav if values else 0.0,
        largest=values[0][1] if values else "",
        top3=fsum(a for a, _ in values[:3]) / nav,
        effective=total**2 / fsum(a**2 for a, _ in values) if total else 0.0,
    )


COUNTS = (
    "requests",
    "submissions",
    "fills",
    "budget_cuts",
    "cash_cuts",
    "budget_blocks",
    "cash_blocks",
    "target_value",
    "budget_cut_value",
    "cash_cut_value",
)


def _replay(b, v):
    tape = defaultdict(list)
    for x in b.orders:
        tape[x["day"]].append(x)
    p = b.p
    prev = cash = p["initial"]
    held, nav, due = {}, {}, defaultdict(float)
    for i, row in enumerate(b.daily, 120):
        day = row["day"]
        assert v.ix[day] == i
        for pay in [k for k in due if k <= day]:
            cash += due.pop(pay)
        for s, t in held.items():
            event = v.events[s].get(i)
            if event:
                pay = event.get("payment") or day
                amount = dividend(t.qty, event)
                if pay <= day:
                    cash += amount
                else:
                    due[pay] += amount
                t.adjust(event)
        used = fsum(t.risk() for t in held.values())
        assert abs(used - row["used_risk"]) < TOL and abs(cash - row["free"]) < TOL, (
            day,
            used,
            cash,
        )
        room = max(0.0, prev * p["budget"] - used) if p["budget"] else None
        totals = defaultdict(float)
        tickets = tape.pop(day, [])
        buys = [x for x in tickets if x["side"] == "BUY"]
        assert [x["symbol"] for x in buys] == sorted({x["symbol"] for x in buys})
        unreserved = cash
        for x in buys:
            if x["reason"] in ("risk_warning", "no_reference"):
                assert not any(x[k] for k in ("reserved", "risk", "submitted", "qty"))
                continue
            target = _target(v, i, x, p, nav, prev)
            cuts = _cuts(x, target, room, unreserved, b.exec.slip)
            for k, n in cuts.items():
                totals[k] += n
            unreserved -= cuts["reserved"]
            if room is not None:
                room = max(0.0, room - cuts["requested_risk"])
        assert abs(totals["reserved"] - row["reserved"]) < TOL
        assert abs(totals["requested_risk"] - row["request_risk"]) < TOL
        # Settle only after checking every reservation, including unfilled bids.
        for x in tickets:
            s, q, price = x["symbol"], x["qty"], x["price"]
            if not q:
                continue
            fees = fsum(x[k] for k in ("commission", "stamp", "transfer", "slippage"))
            if x["side"] == "BUY":
                assert s not in held
                held[s] = Position(q, price, max(0.0, price - 2 * x["atr"]))
                cash -= q * price + fees
            else:
                held[s].qty -= q
                if not held[s].qty:
                    del held[s]
                cash += q * price - fees
        for symbol in getattr(b, "schedule", {}).get(day, {}):
            if symbol in held:
                held[symbol].pending = False
        for event in getattr(b, "conversions", ()):
            if event["settlement"] == day:
                qty = held.pop(event["symbol"]).qty
                assert event["qty"] == qty
                cash += qty * event["price"]
        for s, t in held.items():
            t.update(v.px[s][i], p["trail"])
        snapshot = row["holdings"]
        if isinstance(snapshot, str):
            snapshot = json.loads(snapshot)
        assert snapshot == {s: t.qty for s, t in held.items()}
        assert abs(cash - row["cash"]) < TOL
        assert sum(t.pending for t in held.values()) == row["pending_exits"]
        w = _weights(held, row["nav"])
        assert abs(w["gross"] * row["nav"] - row["mv"]) < TOL
        yield dict(
            day=day,
            **w,
            **{k: totals[k] for k in COUNTS},
            free=row["free"],
            reserved=totals["reserved"],
            used_risk=used / prev,
            preopen_risk=(used + totals["requested_risk"]) / prev,
            close_risk=fsum(t.risk() for t in held.values()) / row["nav"],
        )
        prev = nav[day] = row["nav"]
    assert not tape


def _summary(b, rows):
    levels = np.array([b.p["initial"], *(r["nav"] for r in b.daily)])
    stats = performance(levels, np.diff(levels) / levels[:-1])
    invested = [r["effective"] for r in rows if r["count"]]
    peak = max(rows, key=lambda r: r["top1"])
    stats.update(
        risk=b.p["risks"][0],
        budget=b.p["budget"],
        invested_days=len(invested),
        mean_effective=fsum(invested) / max(1, len(invested)),
        peak_symbol=peak["largest"],
        peak_day=peak["day"],
    )
    for k in ("count", "gross", "top1", "top3", "preopen_risk", "close_risk"):
        stats["mean_" + k] = fsum(r[k] for r in rows) / len(rows)
        stats["max_" + k] = max(r[k] for r in rows)
    for k in COUNTS:
        stats[k] = fsum(r[k] for r in rows)
    for k in ("cash", "budget"):
        stats[k + "_cut_share"] = (
            stats[k + "_cut_value"] / stats["target_value"]
            if stats["target_value"]
            else 0.0
        )
    return stats


def report(root, records):
    if not __debug__:
        raise RuntimeError("The size audit requires assertions")
    daily, summary, diffs = [], {}, []
    views = {}
    for (key, mech, variant), b in records.items():
        assert b.p["risks"] == [RATES[variant]] and not b.exec.hindsight
        assert b.exec.guard == {"auction": None, "guard02": 2}[mech]
        # Indicators are cached only on this view, leaving the replay inputs untouched.
        if id(b.v) not in views:
            views[id(b.v)] = SimpleNamespace(
                px=b.v.px, ix=b.v.ix, events=defaultdict(dict, b.v.events)
            )
        rows = list(_replay(b, views[id(b.v)]))
        labels = dict(strategy=key, mechanism=mech, variant=variant)
        daily.extend({**labels, **r} for r in rows)
        summary[key, mech, variant] = dict(**labels, **_summary(b, rows))
    for (key, mech, variant), row in summary.items():
        if variant == "main":
            continue
        base = summary[key, mech, "main"]
        diffs.append(
            dict(
                strategy=key,
                mechanism=mech,
                variant=variant,
                **{
                    "delta_" + k: row[k] - base[k]
                    for k in (
                        "sharpe",
                        "drawdown",
                        "annual",
                        "mean_count",
                        "mean_effective",
                        "mean_gross",
                        "max_top1",
                        "cash_cut_share",
                        "budget_cut_share",
                    )
                },
            )
        )
    write(root / "size_daily.csv", daily)
    write(root / "size_summary.csv", list(summary.values()))
    if diffs:
        write(root / "size_sensitivity.csv", diffs)
