"""Independent raw OHLC replay, with a separate schedule stated in risk basis points."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from math import fsum
from pathlib import Path
import sys
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round14 import verify, read_gz, save_gz
from studies.cn_trade.validation.audit_round10 import Feed, amt, equal
from studies.cn_trade.validation.audit_round12 import Holding as Parent
from studies.cn_trade.validation.round1 import START


# Independently specified percentages and risk basis points.
PARAM = {
    "G111101": (18, 5, 75, 25, 2, 2),
    "G011101": (12, 5, 75, 25, 2, 2),
    "G101101": (18, 2, 75, 25, 2, 2),
    "G110101": (18, 5, 35, 25, 2, 2),
    "G111001": (18, 5, 75, 10, 2, 2),
    "G111111": (18, 5, 75, 25, 3, 2),
    "G111100": (18, 5, 75, 25, 2, 1),
    "G111110": (18, 5, 75, 25, 3, 1),
    "G000000": (12, 2, 35, 10, 2, 1),
    "G101110": (18, 2, 75, 25, 3, 1),
    "LB": (15, 5, 75, 25, 2, 2),
    "D32": (18, 5, 75, 25, 3, 2),
    "D21": (18, 5, 75, 25, 2, 1),
    "D31": (18, 5, 75, 25, 3, 1),
}
GROUPS = (
    "G111101 G111111 G111100 G111110 LB".split(),
    "G011101 G101101 G110101 G111001 G000000 G101110".split(),
    "D32 D21 D31".split(),
)


class Holding(Parent):
    def add_at(self, d, px, q, k):
        self.add(d, px, q)
        self.active[len(self.active)]["stop"] = px - k * self.n


def audit(case, feed, buy, legs, actions, daily):
    rule, mode = case.split("_")
    split = True
    spec = PARAM[mode]
    bps = spec[2:4]
    denom = (2, 2) if mode.startswith("D") else spec[4:]
    first_risk = bps[0] / 10000
    orders = {(r["symbol"], r["signal"]): r for r in buy}
    ledger = {(r["symbol"], r["entry"], int(r["layer"])): r for r in legs}
    assert len(orders) == len(buy) and len(ledger) == len(legs)
    events = {(r["symbol"], r["ex"], r["kind"]): r for r in actions}
    assert len(events) == len(actions)
    cash = nav = START
    recv = 0.0
    error = 0.0
    book = {}
    waiting = {}
    ended = set()
    paid = {}
    due = defaultdict(list)
    output = []

    def event(a, kind, amount, added=0, div=0.0):
        e = events.pop((a.symbol, str(a.ex), kind))
        assert e["day"] == str(d) and int(e["shares_added"]) == added
        equal(e["dividend"], div)
        equal(e["cash_change"], amount)
        equal(e["receivable"], recv)

    def finish(p):
        p.check(ledger)
        output.append(
            dict(
                case=case,
                symbol=p.s,
                entry=p.entry,
                exit=p.done[1]["exit"],
                layers=len(p.done),
                big=int(p.big),
                partial=int(p.reduced),
                net=fsum(t["net"] for t in p.done.values()),
                first_net=p.done[1]["net"],
                pre=fsum(t["pre"] for t in p.done.values()),
                first_pre=p.done[1]["pre"],
            )
        )

    for d, r in zip(feed.dates, daily, strict=True):
        assert str(d) == r["date"]
        ended.update(feed.h.terminals.get(d, ()))
        if d in feed.week:
            pool = feed.week[d] - ended
        pool -= ended
        for s, (a, _, _) in list(waiting.items()):
            if a["layer"] == "1" and s not in pool:
                assert a["date"] == str(d) and a["status"] == "left_pool"
                del waiting[s]
        for pay in sorted(list(due)):
            if pay > d:
                break
            for act, amount in due.pop(pay):
                cash += amount
                recv -= amount
                event(act, "payment", amount, div=amount)
        for x in feed.subscribe.get(d, ()):
            p = book.get(x.symbol)
            if p and p.entry <= x.record:
                sub = int(p.q * Decimal(str(x.rights)))
                charge = amt(sub, x.price)
                if sub and cash >= charge:
                    paid[x] = sub, charge
                    cash -= charge
                    recv += charge
                    event(x, "subscribe", -charge)
                else:
                    event(x, "waive", 0.0)
        for x in feed.h.actions.get(d, ()):
            s = x.symbol
            p = book.get(s)
            if p:
                p.blocked = True
                if p.entry <= x.record:
                    sub, cost = paid.pop(x, (0, 0.0))
                    recv -= cost
                    div, added = p.action(x, sub, cost)
                    if x.payment and x.payment > d:
                        due[x.payment].append((x, div))
                        recv += div
                        val = 0.0
                    else:
                        val = div
                        cash += div
                    event(x, "ex", val, added, div)
            elif s in waiting:
                waiting[s][1] *= x.multiplier
        assert not book.keys() & ended
        bars = {s: feed.raw[s][d] for s in pool | book.keys() if d in feed.raw[s]}
        for s in sorted(book):
            p = book[s]
            if s in bars:
                price = bars[s][0] * 0.9995
                q = p.price_exit(d, price)
                if q:
                    cash += q * price - q * price * 0.0005
                    if not p.active:
                        finish(book.pop(s))
        for s in sorted(waiting, key=lambda v: (v in book, v)):
            a, n, origin = waiting[s]
            p = book.get(s)
            if not p and s not in bars:
                continue
            del waiting[s]
            assert a["date"] == str(d) and int(a["layer"]) == (
                1 if not p else len(p.active) + 1
            )
            equity = min(nav, origin)
            equal(a["prior"], nav)
            equal(a["origin"], origin)
            equal(a["E"], equity)
            risk = bps[int(a["layer"]) - 1] / 10000
            i = int(a["layer"]) - 1
            capital = spec[i] / 100
            assert int(a["k"]) == spec[4 + i] and int(a["denom"]) == denom[i]
            equal(a["risk"], risk)
            equal(a["capital"], capital)
            equal(a["cash_before"], cash)
            equal(a["N"], n, 1e-9)
            cap = int(origin * first_risk / (denom[0] * n) / 100) * 100
            assert cap == int(a["first_cap"])
            if p and p.blocked:
                status = "ex"
            elif s not in pool:
                status = "left_pool"
            elif s not in bars:
                status = "no_quote"
            elif p and bars[s][0] * 1.0005 < p.last:
                status = "gap_down"
            else:
                px = bars[s][0] * 1.0005
                equal(a["atr_pct"], n / px)
                limits = [equity * risk / (denom[i] * n), equity * capital / px]
                assert int(a["risk_cap"]) == int(limits[0] / 100) * 100
                assert int(a["funding_cap"]) == int(limits[1] / 100) * 100
                if not p:
                    limits.append(cap)
                request = int(min(limits) / 100) * 100
                q = min(request, int(cash / (px * 1.0005) / 100) * 100)
                assert int(a["requested"]) == request and int(a["shares"]) == q
                if not q:
                    status = "below_lot" if not request else "no_cash"
                else:
                    if p is None:
                        p = book[s] = Holding(d, s, px, n)
                        p.origin = origin
                        p.spent = p.risk_used = 0.0
                        p.first = q
                    assert a["entry"] == str(p.entry) and p.first == int(
                        a["first_filled"]
                    )
                    p.spent += px * q
                    p.risk_used += q * denom[i] * n
                    assert (
                        p.spent <= p.origin * sum(spec[:2]) / 100 + 1e-5
                        and p.risk_used <= p.origin * sum(bps) / 10000 + 1e-5
                    )
                    p.add_at(d, px, q, spec[4 + i])
                    equal(a["price"], px)
                    equal(a["commission"], q * px * 0.0005)
                    equal(a["layer_stop"], p.active[len(p.active)]["stop"])
                    equal(
                        a["stop_after"],
                        p.active[1]["stop"]
                        if split
                        else max(t["stop"] for t in p.active.values()),
                    )
                    cash = cash - q * px - q * px * 0.0005
                    status = "full" if q == request else "partial"
            assert status == a["status"], (case, s, d, status, a)
            if status not in ("partial", "full"):
                assert not int(a["shares"])
            equal(a["cash_after"], cash)
        for p in book.values():
            p.mark_close(feed, d, rule, split)
        mv = sum(p.q * p.mark for p in book.values())
        nav = cash + mv + recv
        assert cash >= -0.0001 and nav > 0
        for k, v in (
            ("positions", len(book)),
            ("cash", cash),
            ("market_value", mv),
            ("equity", nav),
            ("receivable", recv),
        ):
            error = max(error, abs(float(r[k]) - v))
            equal(r[k], v, 0.0001)
        for s in pool:
            if s in waiting or s not in bars:
                continue
            c = bars[s][3]
            p = book.get(s)
            if p:
                if (
                    p.reduced
                    or p.blocked
                    or len(p.active) == len(bps)
                    or any(t["target"] for t in p.active.values())
                ):
                    continue
                trigger = p.last + 0.5 * p.n
                if c < trigger:
                    continue
                n, origin = p.n, p.origin
            else:
                info = feed.levels(s, d)
                if not info or info[2] <= 0 or c <= info[0]:
                    continue
                trigger, n, origin = info[0], info[2], nav
            a = orders.pop((s, str(d)))
            equal(a["signal_equity"], nav, 0.0001)
            equal(a["trigger"], trigger)
            equal(a["close"], c)
            if not p:
                assert (
                    int(a["signal_request"])
                    == int(origin * first_risk / (denom[0] * n) / 100) * 100
                )
            waiting[s] = [a, n, origin]
    for p in book.values():
        p.price_exit(None, p.mark)
        finish(p)
    assert all(a["status"] == "expired" for a, _, _ in waiting.values())
    assert not orders and not ledger and not events
    equal(fsum(x["net"] for x in output), nav - START, 0.0001)
    print(
        case,
        len(output),
        "positions",
        len(legs),
        "lots",
        len(actions),
        "events, maximum daily error",
        error,
        flush=True,
    )
    return output


def fixed(feed, rule, mode, orders, lots, base, actions):
    """Lock 2/2N base entries, including campaigns that never added."""
    by = defaultdict(list)
    for x in orders:
        if int(x["shares"]):
            by[x["symbol"], x["entry"]].append(x)
    rights = {
        (x["symbol"], x["ex"]): (int(x["shares_added"]), -float(x["cash_change"]))
        for x in actions
        if x["kind"] == "subscribe"
    }
    leg = {(x["symbol"], x["entry"], int(x["layer"])): x for x in lots}
    pairs = []
    for orig in base:
        s, entry = orig["symbol"], orig["entry"]
        fills = by.pop((s, str(entry)))
        plan = {date.fromisoformat(x["date"]): x for x in fills}
        raw = feed.raw[s]
        actions_by_day = {a.ex: a for a in feed.events[s]}
        p = Holding(entry, s, float(fills[0]["price"]), float(fills[0]["N"]))
        for d in feed.dates[feed.idx[entry] :]:
            if d > entry and d in actions_by_day:
                a = actions_by_day[d]
                if entry <= a.record:
                    assert not (a.rights and orig["exit"] and d > orig["exit"])
                    p.action(a, *rights.get((s, str(d)), (0, 0.0)))
            if d in raw:
                op = raw[d][0]
                p.price_exit(d, op * 0.9995)
                if d != entry and not p.q:
                    break
                if d in plan:
                    x = plan.pop(d)
                    equal(x["price"], op * 1.0005)
                    p.add_at(
                        d,
                        op * 1.0005,
                        int(x["shares"]),
                        PARAM[mode][3 + int(x["layer"])],
                    )
            p.mark_close(feed, d, rule, True)
        if p.q:
            p.price_exit(None, p.mark)
        assert not plan and len(p.done) == orig["layers"]
        for layer, t in p.done.items():
            a = leg.pop((s, str(entry), layer))
            new = str(t["exit"] or "")
            moved = new != a["exit"]
            if mode == "G111101":
                assert not moved and t["q"] == int(a["shares"])
                for name in (
                    "net",
                    "commission",
                    "dividend",
                    "pre",
                    "price",
                    "rights",
                    "cost",
                ):
                    equal(t[name], a[name])
            if moved:
                if layer == 1:
                    assert a["exit"] and (new == "" or new > a["exit"])
                else:
                    assert new and (not a["exit"] or new < a["exit"])
            delta = t["net"] - float(a["net"])
            before = t["pre"] - float(a["pre"])
            if not moved:
                equal(delta, 0)
            pairs.append(
                dict(
                    exit=rule,
                    scheme=mode,
                    symbol=s,
                    entry=entry,
                    layer=layer,
                    shares=fills[layer - 1]["shares"],
                    base_exit=a["exit"],
                    changed_exit=new,
                    base_net=a["net"],
                    changed_net=t["net"],
                    moved=int(moved),
                    delta=delta,
                    post_delta=delta - before,
                    big_before=orig["big"],
                    big_after=int(p.big),
                )
            )
    assert not by and not leg
    return pairs


def main(run, rule, batch):
    old = verify(run)
    if rule == "S0" and batch == 0:
        snap(
            run,
            "validation/audit_round14.py",
            "validation/audit_round12.py",
            "validation/audit_round10.py",
        )
    h, _ = load(old)
    feed = Feed(h)
    for mode in GROUPS[batch]:
        key = rule + "_" + mode
        orders, lots, actions, days = (
            read_gz(run, key, t) for t in ("orders", "lots", "actions", "daily")
        )
        assert len(days) == 2417 and all(
            x["case"] == key for tbl in (orders, lots, actions, days) for x in tbl
        )
        positions = audit(key, feed, orders, lots, actions, days)
        save_gz(run, key, "positions", positions)
        if mode == "LB":
            assert read_gz(run, key, "positions") == read_gz(old, key, "positions")
        if mode == "G111101":
            pairs = []
            for trial in ("G111101", "G111111", "G111100", "G111110"):
                obs = fixed(feed, rule, trial, orders, lots, positions, actions)
                assert len(obs) == len(lots)
                if trial != "G111101":
                    pairs.extend(obs)
            save_gz(run, key, "fixed", pairs)
            print(
                rule,
                "locked buys",
                len(positions),
                len(lots),
                "2/2N validated",
                flush=True,
            )


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
