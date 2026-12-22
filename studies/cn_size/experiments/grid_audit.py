"""Reconstruct the order stream from prior raw bars without using the trading engine or Paths."""

import json
import os
from bisect import bisect_left
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from functools import lru_cache
from math import fsum

from common import close, dump
from grid_common import GROUPS, data, loadgz


def market(h):
    acts = defaultdict(list)
    for dt, events in sorted(h.actions.items()):
        if dt in h.idx:
            for e in events:
                acts[e.symbol].append((h.idx[dt], e.multiplier))
    valid = {s: v.data[:, 4].nonzero()[0].tolist() for s, v in h.daily.items()}

    @lru_cache(maxsize=60000)
    def calc(s, i):
        indices = valid[s]
        idx = bisect_left(indices, i)
        if idx < 55:
            return None, None
        xs = indices[idx - 55 : idx]
        v = h.daily[s].data
        arr = v[xs, 1:4].tolist()
        for step, m in acts[s]:
            if xs[0] < step <= i:
                for k in range(bisect_left(xs, step)):
                    arr[k] = [round(x * m, 10) for x in arr[k]]
        low = min(x[1] for x in arr[-20:])
        if v[i, 3] <= max(x[0] for x in arr):
            return None, low
        tr = [max(b[0], a[2]) - min(b[1], a[2]) for a, b in zip(arr[-21:-1], arr[-20:])]
        return sum(tr) / 20, low

    return calc


def distribute(n, book):
    ratios = {
        k: Fraction(n * v["qty"], sum(x["qty"] for x in book.values()))
        for k, v in book.items()
    }
    result = {k: int(x) for k, x in ratios.items()}
    priority = sorted(result, key=lambda k: (int(ratios[k]) - ratios[k], k))
    for k in priority[: n - sum(result.values())]:
        result[k] += 1
    return result


def audit(out, h, plan, tag, calc):
    if tag == "LB":
        money = (15, 5)
        split = (75, 25)
        multiples = (2, 2)
    else:
        money = (18 if tag[1] == "1" else 12, 5 if tag[2] == "1" else 2)
        split = (75 if tag[3] == "1" else 35, 25 if tag[4] == "1" else 10)
        multiples = (3 if tag[5] == "1" else 2, 2 if tag[6] == "1" else 1)
    folder = out / tag
    records = loadgz(folder / "daily.csv.gz")
    orders = loadgz(folder / "orders.csv.gz")
    executions = iter(orders)
    ledger = {(x["date"], x["symbol"]): x for x in loadgz(folder / "actions.csv.gz")}
    layers = loadgz(folder / "layers.csv.gz")
    lots = {(x["date"], x["symbol"]): x for x in layers}
    book = {}
    state = {}
    pending = {}
    realized = 0.0
    cash = previous = 1e7
    peak_error = 0.0
    partial_sales = multi = bonus_events = 0

    def mark(v, px, fee):
        return v["qty"] * px + v["income"] - fee - v["cost"]

    for today, row in zip(h.sessions, records, strict=True):
        day = str(today)
        i = h.idx[today]
        assert day == row["day"]
        if today in plan:
            active = set(plan[today].symbols)
        for a in h.actions.get(today, ()):
            s = a.symbol
            if s in pending and pending[s][0] == "BUY" and s in active:
                pending[s][3] *= a.multiplier
            if s not in book:
                continue
            info = state[s]
            info["frozen"] = True
            if info["start"] > str(a.record):
                continue
            old = sum(v["qty"] for v in book[s].values())
            bonus = int((Decimal(str(a.bonus)) + Decimal(str(a.transfer))) * old)
            cents = int(
                (Decimal(str(a.cash)) * 100 * old).quantize(
                    Decimal(1), rounding=ROUND_HALF_UP
                )
            )
            cash += cents / 100
            change = distribute(bonus, book[s])
            dividends = distribute(cents, book[s])
            if bonus:
                bonus_events += 1
                info["lock"] = max(info["lock"], str(a.listing))
            e = ledger.pop((day, s))
            assert list(change.values()) == list(map(int, e["split"].split("|")))
            close(cents / 100, float(e["dividend"]))
            assert int(e["shares"]) == old and sum(change.values()) == int(e["bonus"])
            for k, v in book[s].items():
                v["qty"] += change[k]
                v["income"] += dividends[k] / 100
                v["stop"] = round(v["stop"] * a.multiplier, 10)
            info["mark"] = round(info["mark"] * a.multiplier, 10)
        for side in ["SELL", "BUY", "ADD"]:
            for s in sorted([x for x in pending if pending[x][0] == side]):
                _, signal, seed, n, levels, reason = pending[s]
                bar = h.daily[s].data[i]
                p = float(bar[0]) * 1.0005
                cancelled = ""
                if side == "ADD":
                    assert str(h.dates[i - 1]) == signal
                    if state[s]["frozen"]:
                        cancelled = "ex"
                    elif s not in active:
                        cancelled = "left_pool"
                    elif not bar[4]:
                        cancelled = "suspended"
                    elif p < book[s][max(book[s])]["price"]:
                        cancelled = "below_last"
                elif side == "BUY" and s not in active:
                    cancelled = "left_pool"
                elif not bar[4] or (side == "SELL" and state[s]["lock"] > day):
                    continue
                del pending[s]
                o = next(executions)
                assert (o["date"], o["symbol"], o["side"], o["signal"]) == (
                    day,
                    s,
                    side,
                    signal,
                )
                close(cash, float(o["cash_before"]))
                close(n, float(o["N"]))
                close(seed, float(o["seed"]))
                close(previous, float(o["previous"]))
                base = min(seed, previous)
                close(base, float(o["E"]))
                qty = fee = 0
                if cancelled:
                    assert o["reason"] == cancelled
                elif side == "SELL":
                    assert reason == o["reason"] and levels == list(
                        map(int, o["sold_layers"].split("|"))
                    )
                    price = float(bar[0]) * 0.9995
                    close(price, float(o["price"]))
                    for k in levels:
                        leg = book[s].pop(k)
                        r = leg["record"]
                        assert (
                            day == r["exit"]
                            and day > r["date"]
                            and int(r["qty"]) == leg["qty"]
                        )
                        close(leg["stop"], float(r["stop"]))
                        close(leg["income"], float(r["div"]))
                        qty += leg["qty"]
                        cost = price * leg["qty"] * 0.0005
                        gain = mark(leg, price, cost)
                        close(gain, float(r["pnl"]))
                        close(cost, float(r["sell_fee"]))
                        realized += gain
                    fee = price * qty * 0.0005
                    cash += price * qty * 0.9995
                    if book[s]:
                        assert set(book[s]) == {1} and levels == [2]
                        partial_sales += 1
                        multi += int(len(levels) > 1)
                        state[s]["frozen"] = True
                    else:
                        del book[s]
                        del state[s]
                else:
                    l = 1 if side == "BUY" else max(book[s]) + 1
                    assert int(o["layer"]) == l and l <= len(split)
                    if l > 1:
                        assert not state[s]["frozen"] and s in active
                    risk = base * split[l - 1] / 10000
                    value = base * money[l - 1] / 100
                    close(value, float(o["value"]))
                    close(risk, float(o["risk"]))
                    close(p, float(o["price"]))
                    cap = min(
                        int(risk / (100 * multiples[l - 1] * n)), int(value / (100 * p))
                    )
                    if l == 1:
                        cap = min(
                            cap,
                            int(seed * (split[0] / 10000) / (100 * multiples[0] * n)),
                        )
                    qty = 100 * min(cap, int(cash / (100 * p * 1.0005)))
                    assert int(o["target"]) == 100 * cap
                    assert o["reason"] == (
                        "below_lot"
                        if not cap
                        else "insufficient_cash"
                        if not qty
                        else "full"
                        if qty == cap * 100
                        else "cash_limited"
                    )
                    if qty:
                        fee = p * qty / 2000
                        cash -= qty * p * 1.0005
                        if l == 1:
                            assert s not in book
                            book[s] = {}
                            state[s] = dict(
                                seed=seed, start=day, n=n, frozen=False, lock="", mark=p
                            )
                        r = lots.pop((day, s))
                        assert (
                            int(r["shares"]) == qty
                            and r["entry"] == state[s]["start"]
                            and int(r["layer"]) == l
                        )
                        close(p, float(r["price"]))
                        close(fee, float(r["buy_fee"]))
                        close(base, float(r["E"]))
                        stop = p - multiples[l - 1] * n
                        book[s][l] = dict(
                            qty=qty,
                            price=p,
                            stop=stop,
                            record=r,
                            cost=qty * p * 1.0005,
                            income=0.0,
                        )
                assert qty == int(o["shares"]) and cash >= -1e-5
                close(fee, float(o["fee"]))
                close(cash, float(o["cash_after"]))
        values = []
        running = 0.0
        for s, group in book.items():
            if h.daily[s].data[i, 4]:
                state[s]["mark"] = float(h.daily[s].data[i, 3])
            price = state[s]["mark"]
            values.append(sum(v["qty"] for v in group.values()) * price)
            for v in group.values():
                gain = mark(v, price, 0)
                running += gain
                if day == "2021-12-31":
                    close(gain, float(v["record"]["prior"]))
                if today == h.dates[-1]:
                    assert (
                        not v["record"]["exit"] and int(v["record"]["qty"]) == v["qty"]
                    )
                    close(gain, float(v["record"]["pnl"]))
        eq = cash + fsum(values)
        close(eq, 1e7 + realized + running)
        close(cash, float(row["cash"]))
        close(eq, float(row["equity"]))
        peak_error = max(peak_error, abs(eq - float(row["equity"])))
        assert len(values) == int(row["names"])
        close(
            fsum(values) ** 2 / fsum(x * x for x in values) if values else 0,
            float(row["effective"]),
        )
        close(
            fsum(sorted(values)[-3:]) / fsum(values) if values else 0,
            float(row["top3"]),
        )
        close(max(values, default=0) / eq, float(row["top_eq"]))
        for s in sorted(active | book.keys()):
            if s in pending or h.daily[s].data[i, 4] <= 0:
                continue
            atr, low = calc(s, i)
            if s not in book:
                if atr and atr > 0:
                    pending[s] = ["BUY", day, eq, atr, [], None]
                continue
            c = state[s]["mark"]
            hit = [k for k, v in book[s].items() if v["stop"] >= c]
            reason = (
                "fixed_stop"
                if 1 in hit
                else "breakdown"
                if c < low
                else "layer_stop"
                if hit
                else ""
            )
            seed, n = state[s]["seed"], state[s]["n"]
            if reason:
                pending[s] = [
                    "SELL",
                    day,
                    seed,
                    n,
                    hit if reason == "layer_stop" else list(book[s]),
                    reason,
                ]
            elif (
                s in active
                and not state[s]["frozen"]
                and len(book[s]) < len(split)
                and c >= book[s][max(book[s])]["price"] + n / 2
            ):
                pending[s] = ["ADD", day, seed, n, [], None]
        previous = eq
    expired = json.loads((folder / "expired.json").read_text())
    assert {s: q[0] for s, q in pending.items()} == {
        s: q["side"] for s, q in expired.items()
    }
    assert not lots and not ledger and next(executions, None) is None
    return dict(
        scheme=tag,
        days=len(records),
        orders=len(orders),
        buys=len(layers),
        added=sum(int(r["layer"]) > 1 for r in layers),
        reductions=partial_sales,
        multiple=multi,
        bonus=bonus_events,
        abs_error=peak_error,
    )


if __name__ == "__main__":
    a, h, plan, _ = data()
    calc = market(h)
    batch = int(os.environ["SIZE_BATCH"])
    tests = []
    for tag in GROUPS[batch]:
        tests.append(audit(a.run, h, plan, tag, calc))
        print(tests[-1])
    dump(a.run / f"verified{batch}.json", tests)
