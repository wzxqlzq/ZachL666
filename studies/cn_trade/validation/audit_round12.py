"""Raw bar oracle. No strategy, simulator or public portfolio calls."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from math import fsum
from pathlib import Path
import sys
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.validation.audit_round10 import Feed, amt, equal
from studies.cn_trade.validation.round1 import START, rows, save

SPLIT = date(2021, 12, 31)


def spread(total, sizes):
    total = int(total)
    ratios = [Decimal(total * q) / sum(sizes) for q in sizes]
    result = [int(x) for x in ratios]
    for _ in range(total - sum(result)):
        k = max(range(len(sizes)), key=lambda i: ratios[i] - result[i])
        result[k] += 1
    return result


class Holding:
    def __init__(self, d, s, px, n):
        self.s = s
        self.entry = d
        self.n = n
        self.basis = self.mark = px
        self.high = self.floor = 0.0
        self.big = self.reduced = self.blocked = False
        self.unlock = d
        self.active = {}
        self.done = {}

    @property
    def q(self):
        return sum(x["q"] for x in self.active.values())

    def add(self, d, px, q):
        assert not (self.blocked or self.reduced or self.done)
        i = len(self.active) + 1
        self.active[i] = dict(
            q=q,
            buy=d,
            cost=q * px * 1.0005,
            stop=max(0, px - 2 * self.n),
            dividend=0.0,
            rights=0.0,
            target=None,
            why="",
            pre=0.0,
        )
        self.last = px

    def action(self, a, sub=0, paid=0.0):
        self.blocked = True
        qty = self.q
        div = amt(qty, a.cash)
        added = int(qty * (Decimal(str(a.bonus)) + Decimal(str(a.transfer)))) + sub
        if added and a.listing:
            self.unlock = max(self.unlock, a.listing)
        parts = list(self.active.values())
        w = [t["q"] for t in parts]
        shares = spread(added, w)
        money = spread(round(div * 100), w)
        cost = spread(round(paid * 100), w)
        for i, t in enumerate(parts):
            t["q"] += shares[i]
            t["dividend"] += money[i] / 100
            t["rights"] += cost[i] / 100
            t["stop"] = round(t["stop"] * a.multiplier, 10)
        for field in ("basis", "high", "floor", "mark"):
            setattr(self, field, round(getattr(self, field) * a.multiplier, 10))
        return div, added

    def price_exit(self, d, px):
        targets = [i for i, t in self.active.items() if not d or t["target"]]
        if d and d < self.unlock:
            return 0
        partial = bool(d and len(targets) < len(self.active))
        self.reduced |= bool(d and targets and partial)
        qty = 0
        for i in targets:
            t = self.active.pop(i)
            q = t["q"]
            qty += q
            fee = q * px * 0.0005 if d else 0.0
            net = q * px - fee + t["dividend"] - t["cost"] - t["rights"]
            t.update(net=net, commission=fee, price=px, exit=d, partial=partial)
            if d and d <= SPLIT:
                t["pre"] = net
            self.done[i] = t
        return qty

    def mark_close(self, feed, d, rule, separate):
        raw = feed.raw[self.s]
        if d in raw:
            _, hi, _, self.mark, _ = raw[d]
            self.high = max(hi, self.high)
            self.floor = max(self.floor, 0.9 * self.high)
            self.big |= hi >= round(self.basis * 1.3, 10)
            channel = feed.levels(self.s, d)[1] if rule == "S0" else self.floor
            common = self.mark < channel if rule == "S0" else self.mark <= channel
            fixed = (
                self.active[1]["stop"]
                if separate
                else max(x["stop"] for x in self.active.values())
            )
            for t in self.active.values():
                if t["target"]:
                    continue
                if self.mark <= fixed:
                    why = "fixed_stop"
                elif common:
                    why = "breakdown" if rule == "S0" else "percent_trail"
                elif separate and self.mark <= t["stop"]:
                    why = "layer_stop"
                else:
                    continue
                t["target"], t["why"] = d, why
        if d == SPLIT:
            for t in self.active.values():
                t["pre"] = t["q"] * self.mark + t["dividend"] - t["cost"] - t["rights"]

    def check(self, ledger):
        for i, t in self.done.items():
            r = ledger.pop((self.s, str(self.entry), i))
            assert (r["buy"], r["exit"], r["signal"], r["reason"], r["partial"]) == (
                str(t["buy"]),
                str(t["exit"] or ""),
                str(t["target"] or ""),
                t["why"] if t["exit"] else "open",
                str(t["partial"]),
            ), (r, t)
            assert int(r["shares"]) == t["q"]
            for field in (
                "net",
                "pre",
                "commission",
                "cost",
                "price",
                "rights",
                "dividend",
            ):
                equal(t[field], r[field])
            equal(t["stop"], r["layer_stop"])


def audit(case, feed, buy, legs, actions, daily):
    rule, mode = case.split("_")
    split = mode == "Layer"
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
            a, n, budget = waiting[s]
            p = book.get(s)
            if not p and s not in bars:
                continue
            del waiting[s]
            assert a["date"] == str(d) and int(a["layer"]) == (
                1 if not p else len(p.active) + 1
            )
            equal(a["E"], nav)
            equal(a["cash_before"], cash)
            equal(a["N"], n, 1e-9)
            cap = int(budget / (2 * n) / 100) * 100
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
                limits = (
                    [cap] if mode == "C" else [nav * 0.005 / (2 * n), nav * 0.05 / px]
                )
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
                        p.budget = budget
                        p.first = q
                    assert a["entry"] == str(p.entry) and p.first == int(
                        a["first_filled"]
                    )
                    p.add(d, px, q)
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
                    or len(p.active) == 4
                    or any(t["target"] for t in p.active.values())
                ):
                    continue
                trigger = p.last + 0.5 * p.n
                if c < trigger:
                    continue
                n, budget = p.n, p.budget
            else:
                info = feed.levels(s, d)
                if not info or info[2] <= 0 or c <= info[0]:
                    continue
                trigger, n, budget = info[0], info[2], nav * 0.005
            a = orders.pop((s, str(d)))
            equal(a["signal_equity"], nav, 0.0001)
            equal(a["trigger"], trigger)
            equal(a["close"], c)
            if not p:
                assert int(a["signal_request"]) == int(budget / (2 * n) / 100) * 100
            waiting[s] = [a, n, budget]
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


def fixed(feed, rule, buys, base, actions):
    """Revalue Dual's immutable buys, selling each layer at its own stop or the common exit."""
    by = defaultdict(list)
    for x in buys:
        if x["case"] == rule + "_Dual" and int(x["shares"]):
            by[x["symbol"], x["entry"]].append(x)
    right = {
        (x["symbol"], x["ex"]): (int(x["shares_added"]), -float(x["cash_change"]))
        for x in actions
        if x["case"] == rule + "_Dual" and x["kind"] == "subscribe"
    }
    out = []
    for orig in base:
        if orig["case"] != rule + "_Dual":
            continue
        s = orig["symbol"]
        entry = orig["entry"]
        fills = by.pop((s, str(entry)))
        if len(fills) == 1:
            continue
        plan = {date.fromisoformat(x["date"]): x for x in fills}
        raw = feed.raw[s]
        events = {a.ex: a for a in feed.events[s]}
        p = Holding(entry, s, float(fills[0]["price"]), float(fills[0]["N"]))
        for j in range(feed.idx[entry], len(feed.dates)):
            d = feed.dates[j]
            if d > entry and d in events:
                a = events[d]
                if entry <= a.record:
                    if a.rights and orig["exit"] and d > orig["exit"]:
                        print("Post-exit rights waived", rule, s, d)
                        p.action(a)
                    else:
                        p.action(a, *right.get((s, str(d)), (0, 0.0)))
            if d in raw:
                op = raw[d][0]
                p.price_exit(d, op * 0.9995)
                if d != entry and not p.q:
                    break
                if d in plan:
                    x = plan.pop(d)
                    assert not p.reduced and not p.blocked
                    p.add(d, op * 1.0005, int(x["shares"]))
            p.mark_close(feed, d, rule, True)
        if p.q:
            p.price_exit(None, p.mark)
        assert not plan and len(p.done) == orig["layers"]
        close = p.done[1]["exit"]
        moved = orig["exit"] != close
        if moved:
            assert orig["exit"] and (close is None or orig["exit"] < close)
        first = p.done[1]["net"]
        full = fsum(t["net"] for t in p.done.values())
        pre = fsum(t["pre"] for t in p.done.values())
        if not moved:
            equal(full, orig["net"], 0.0001)
        else:
            assert min(t["exit"] for t in p.done.values() if t["exit"]) == orig["exit"]
        out.append(
            dict(
                exit_rule=rule,
                symbol=s,
                entry=entry,
                layers=len(fills),
                dual_exit=orig["exit"],
                layer_exit=close,
                early=int(moved),
                big=int(p.big),
                lost_big=int(p.big and not orig["big"]),
                dual_net=orig["net"],
                layer_net=full,
                delta=full - orig["net"],
                first_delta=first - orig["first_net"],
                post_delta=(full - pre) - (orig["net"] - orig["pre"]),
                post_first=(first - p.done[1]["pre"])
                - (orig["first_net"] - orig["first_pre"]),
            )
        )
    assert not by
    return out


def main(run):
    snap(
        run,
        "validation/audit_round12.py",
        "validation/audit_round10.py",
        "validation/test_round12.py",
        "validation/test_round2.py",
        "validation/replay_round2.py",
    )
    h, _ = load(run)
    feed = Feed(h)
    buys = rows(run / "buy_orders.csv")
    assert sorted(
        [x for x in buys if int(x["layer"]) > 1 and int(x["shares"])],
        key=lambda x: (x["case"], x["date"], x["symbol"]),
    ) == rows(run / "add_fills.csv")
    data = [
        buys,
        rows(run / "lots.csv"),
        rows(run / "actions.csv"),
        rows(run / "daily.csv"),
    ]
    positions = []
    pairs = []
    for rule in ("S0", "F10"):
        for group in ("C", "Dual", "Layer"):
            case = rule + "_" + group
            positions += audit(
                case, feed, *[[x for x in table if x["case"] == case] for table in data]
            )
        pairs += fixed(feed, rule, buys, positions, data[2])
    assert len(data[3]) == 6 * 2417
    save(run / "positions.csv", positions)
    save(run / "fixed.csv", pairs)
    print(
        "Verified",
        len(positions),
        "positions,",
        len(pairs),
        "paired layered positions",
        flush=True,
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
