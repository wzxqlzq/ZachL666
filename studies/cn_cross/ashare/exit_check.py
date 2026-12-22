"""Reconstruct CN exits from fills, raw bars and entitlements, without book state changes."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import fsum
from pathlib import Path

import numpy as np

from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.validation.metrics import performance
from studies.cn_cross.validation.refill import bonus, dividend


FULL = ("stop", "trail")
TRIM = ("reduce_cap", "reduce_budget", "reduce_both")


@dataclass
class Position:
    qty: int
    stop: float
    peak: float = 0
    trail: float = 0
    mark: float = 0
    signal_mark: float = 0
    reason: str = ""
    signal: str = ""
    nav: float = 0
    basis: float = 0
    cash: float = 0
    actions: int = 0

    def adjust(self, e):
        assert not float(e.get("rights", 0))
        self.cash += dividend(self.qty, e)
        self.qty += bonus(self.qty, e)
        self.actions += 1
        for attr in ("stop", "peak", "trail", "mark"):
            setattr(self, attr, round(getattr(self, attr) * float(e["multiplier"]), 10))

    def close(self, bar, row, width):
        # Once triggered the original signal survives failed or partial fills.
        if self.reason:
            return
        if bar[4] > 0:
            self.mark = float(bar[3])
            self.peak = max(self.peak, float(bar[1]))
            self.trail = max(self.trail, self.peak * (1 - width))
            if self.mark <= self.stop:
                self.reason = "stop"
            elif self.mark <= self.trail:
                self.reason = "trail"
        # Dynamic trims are recomputed each close, including suspended days.
        self.signal, self.nav = row["day"], row["nav"]
        self.signal_mark = self.mark
        self.basis, self.cash, self.actions = self.mark * self.qty, 0, 0

    def sell(self, x, lag):
        q = x["qty"]
        assert 0 <= q <= self.qty and self.signal == x["signal"] and lag >= 1
        if self.reason:
            assert x["reason"] == self.reason
        else:
            assert x["reason"] in TRIM and lag == 1
        fraction = q / self.qty
        basis, cash = self.basis * fraction, self.cash * fraction
        gross = q * x["price"] + cash - basis
        fees = fsum(x[k] for k in ("commission", "stamp", "transfer", "slippage"))
        net = gross - fees
        event = dict(
            symbol=x["symbol"],
            reason=x["reason"],
            signal=self.signal,
            day=x["day"],
            sessions=lag,
            status=x["status"],
            submitted=x["submitted"],
            qty=q,
            signal_mark=self.signal_mark,
            fill_open=x["price"] if q else None,
            actions=self.actions,
            dividends=cash,
            basis=basis,
            fees=fees,
            gross_gap=gross / basis if q else None,
            net_gap=net / basis if q else None,
            net_cny=net if q else None,
            nav_effect=net / self.nav if q else None,
        )
        self.qty -= q
        self.basis -= basis
        self.cash -= cash
        return event


def reconstruct(b):
    v = b.v
    index = {day: i for i, day in enumerate(v.days)}
    tape = defaultdict(list)
    for x in b.orders:
        tape[x["day"]].append(x)
    live, events = {}, []
    for row in b.daily:
        day = row["day"]
        i = index[day]
        for symbol in getattr(b, "schedule", {}).get(day, {}):
            if symbol in live:
                live[symbol].reason = ""
        for event in getattr(b, "conversions", ()):
            if event["settlement"] == day:
                assert live.pop(event["symbol"]).qty == event["qty"]
        required = {s for s, p in live.items() if p.reason}
        for s, p in live.items():
            e = v.events.get(s, {}).get(i)
            if e:
                p.adjust(e)
        attempted = set()
        for x in tape.pop(day, ()):
            s, q = x["symbol"], x["qty"]
            if x["side"] == "BUY":
                if q:
                    assert s not in live
                    live[s] = Position(q, max(0.0, x["price"] - 2 * x["atr"]))
                continue
            assert x["side"] == "SELL" and s not in attempted
            attempted.add(s)
            events.append(live[s].sell(x, i - index[x["signal"]]))
            if not live[s].qty:
                del live[s]
        assert required <= attempted, (day, "missing exit", required - attempted)
        assert {s: p.qty for s, p in live.items()} == row["holdings"], day
        for s, p in live.items():
            p.close(v.px[s][i], row, b.p["trail"])
        assert sum(bool(p.reason) for p in live.values()) == row["pending_exits"], day
    assert not tape
    pending = {s: (p.signal, p.reason) for s, p in live.items() if p.reason}
    assert pending == {s: (sig, kind) for s, (sig, _, kind) in b.sells.items()}
    for s, (_, cap, extra) in b.pending.items():
        assert s not in pending and (cap or extra)
        reason = (
            "reduce_both" if cap and extra else "reduce_cap" if cap else "reduce_budget"
        )
        pending[s] = (live[s].signal, reason)
    return events, {(s, sig, kind) for s, (sig, kind) in pending.items()}


def stats(events, pending, kinds):
    rows = [e for e in events if e["reason"] in kinds]
    end = {sig for sig in pending if sig[2] in kinds}
    signals = {(e["symbol"], e["signal"], e["reason"]) for e in rows} | end
    fills = [e for e in rows if e["qty"]]
    failed = Counter(e["status"] for e in rows if not e["qty"])
    worst = min(fills, key=lambda e: e["net_gap"], default={})
    gaps = [e["net_gap"] for e in fills]
    return dict(
        signals=len(signals),
        attempts=len(rows),
        fills=len(fills),
        missed=failed.total(),
        partial=sum(e["status"] == "partial" for e in fills),
        pending=len(end),
        down_limit=failed["down_limit"],
        locked=failed["locked"],
        no_quote=failed["no_quote"],
        no_reference=failed["no_reference"],
        delayed_fills=sum(e["sessions"] > 1 for e in fills),
        max_sessions=max((e["sessions"] for e in fills), default=None),
        action_fills=sum(bool(e["actions"]) for e in fills),
        gross_mean=np.mean([e["gross_gap"] for e in fills]) if fills else None,
        net_mean=np.mean(gaps) if gaps else None,
        net_p05=np.quantile(gaps, 0.05) if fills else None,
        net_weighted=fsum(e["net_cny"] for e in fills) / fsum(e["basis"] for e in fills)
        if fills
        else None,
        worst_gap=worst.get("net_gap"),
        worst_symbol=worst.get("symbol"),
        worst_signal=worst.get("signal"),
        worst_day=worst.get("day"),
        worst_gap_nav=worst.get("nav_effect"),
        min_nav_effect=min((e["nav_effect"] for e in fills), default=None),
    )


def metrics(b):
    levels = np.array([b.p["initial"], *(row["nav"] for row in b.daily)])
    return performance(levels, levels[1:] / levels[:-1] - 1)


def report(root, records):
    summary, reasons, details = [], [], []
    for (key, mechanism, variant), b in records.items():
        if variant not in ("main", "trail11", "trail13"):
            continue
        tags = dict(key=key, mechanism=mechanism, variant=variant, trail=b.p["trail"])
        events, pending = reconstruct(b)
        now, main = metrics(b), metrics(records[key, mechanism, "main"])
        summary.append(
            dict(
                **tags,
                **now,
                dd_ok=now["drawdown"] >= -0.30,
                delta_sharpe=now["sharpe"] - main["sharpe"],
                delta_drawdown=now["drawdown"] - main["drawdown"],
                **stats(events, pending, FULL),
            )
        )
        for kind in FULL + TRIM:
            reasons.append(dict(**tags, reason=kind, **stats(events, pending, (kind,))))
        details.extend({**tags, **e} for e in events)
    for name, rows in (("summary", summary), ("reasons", reasons), ("events", details)):
        write(Path(root) / f"exit_{name}.csv", rows)
