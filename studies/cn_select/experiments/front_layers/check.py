"""Independent unlevered replay with original vn.py Account + Entitlements.
Reconstruct all desired orders and shares without consulting the first ledger.
"""

import sys
from datetime import date, datetime, timedelta
from collections import defaultdict
from math import isclose, floor
from statistics import correlation, StatisticsError
from functools import lru_cache
import numpy as np
from vnpy_research.portfolio import Account, Position, Entitlements
from vnpy_research.data.actions import load_actions
from settings import (
    ROOT,
    DATA,
    SRC,
    OUT,
    names,
    days,
    si,
    di,
    sched,
    read,
    write,
    ends,
    settle,
)

config = dict(
    E=(25, 25, 25, 25),
    T=(40, 30, 20, 10),
    H=(50, 25, 15, 10),
    K=(60, 20, 10, 10),
    B=(75, 25),
    S=(100,),
)
bars = np.load(ROOT / "prices.npz")["bars"]
dt = {d: date.fromisoformat(d) for d in days}
events = load_actions(DATA, set(names), dt[days[0]], dt[days[-1]])
codes = defaultdict(dict)
for t in read(SRC / "industry.csv"):
    codes[t["snap_date"]][t["symbol"]] = t["label"][:3]
stamps = sorted(codes, reverse=True)


def close(x, y):
    assert isclose(float(x), float(y), abs_tol=0.00001, rel_tol=1e-10), (x, y)


@lru_cache(maxsize=20000)
def match(s, t, d):
    from market import returns, di as cal

    i = cal[d] - 1
    x, y = returns[si[s], i - 60 : i], returns[si[t], i - 60 : i]
    take = np.isfinite(x + y)
    if take.sum() < 40:
        return False
    try:
        return correlation(x[take], y[take]) >= 0.70
    except StatisticsError:
        return False


def permitted(s, held, d, scheme):
    flags = []
    if "I" in scheme:
        date_limit = (dt[days[di[d] - 1]] - timedelta(days=31)).isoformat()
        table = codes[next(x for x in stamps if x <= date_limit)]
        if table.get(s) and sum(table.get(t) == table[s] for t in held) >= 2:
            flags.append("industry")
    if "R" in scheme and any(match(s, t, d) for t in held):
        flags.append("correlation")
    return "+".join(flags)


def resize(alloc, qty):
    total = sum(q for q, stop in alloc.values())
    parts = {leg: q * qty // total for leg, (q, stop) in alloc.items()}
    order = sorted(alloc, key=lambda i: (-(alloc[i][0] * qty % total), i))
    for level in order[: qty - sum(parts.values())]:
        parts[level] += 1
    for level, n in parts.items():
        alloc[level][0] = n


def check(key, scheme, exclude="", folder=None):
    weights = config[scheme[1]]
    separate = scheme.startswith("L")
    acct = Account(1e7)
    ent = Entitlements(acct, events)
    state = {}
    new = {}
    more = {}
    sales = {}
    dead = set()
    orders = []
    sells = []
    curve = []
    firstrisk = {}
    prev = 1e7
    realloc = 0
    for index, d in enumerate(days):
        day = dt[d]
        at = datetime.combine(day, datetime.min.time())
        if d in sched[key]:
            pool = sched[key][d]
            new = {s: v for s, v in new.items() if s in pool}
        dead.update(ends[d])
        for s in ends[d]:
            new.pop(s, None)
        ent.open(day)
        for a in events.get(day, ()):
            s = a.symbol
            if s in new:
                new[s][1] *= a.multiplier
            if s not in state:
                continue
            v = state[s]
            v["done"] = True
            qty = acct.positions[s].shares
            if sum(q for q, _ in v["parts"].values()) != qty:
                resize(v["parts"], qty)
                realloc += 1
            for part in v["parts"].values():
                part[1] = round(part[1] * a.multiplier, 10)
        for s, cashback in settle[d].items():
            if s in state:
                acct.cash += cashback * acct.positions.pop(s).shares
                del state[s]
                sales.pop(s, None)
        for s in sorted(sales):
            p = acct.positions[s]
            op = float(bars[index, si[s], 0])
            if s in dead or not op or (p.locked_until and p.locked_until > day):
                continue
            v = state[s]
            ids = sales.pop(s)
            count = sum(v["parts"].pop(j)[0] for j in ids)
            p.shares -= count
            acct.cash += count * op * 0.9995**2
            if p.shares:
                v["done"] = True
            else:
                del state[s], acct.positions[s]
            sells.append((d, s, ",".join(map(str, sorted(ids))), count, p.shares))
        for s in sorted(new) + sorted(more):
            op = float(bars[index, si[s], 0])
            price = op * 1.0005
            first = s in new
            if first:
                if not op:
                    continue
                anchor, unit, signal = new.pop(s)
                j = 1
                block = permitted(s, acct.positions, d, scheme) if "_" in scheme else ""
            else:
                v = state[s]
                anchor, unit, signal = v["equity"], v["atr"], more.pop(s)
                j = len(v["parts"]) + 1
                block = (
                    "ex"
                    if v["done"]
                    else "left_pool"
                    if s not in pool
                    else "no_quote"
                    if not op
                    else "below_last"
                    if op < v["last"]
                    else ""
                )
            ref = min(prev, anchor)
            risk = weights[j - 1] / 10000
            cost = weights[j - 1] / 500
            amount = 0
            if not block:
                target = min(ref * risk / (2 * unit), ref * cost / price)
                if first:
                    target = min(target, anchor * risk / (2 * unit))
                cap = 100 * floor(target / 100)
                amount = 100 * floor(min(target, acct.cash / (price * 1.0005)) / 100)
                block = (
                    "below_lot"
                    if cap == 0
                    else "cash"
                    if not amount
                    else "partial"
                    if amount < cap
                    else "full"
                )
            orders.append((d, s, j, amount, signal, block, unit, ref))
            if amount:
                acct.cash -= amount * price * 1.0005
                if first:
                    state[s] = dict(parts={}, equity=anchor, atr=unit, done=False)
                    acct.positions[s] = Position(
                        s, amount, at, price, price * amount * 0.0005, price - 2 * unit
                    )
                    firstrisk[s] = anchor
                else:
                    acct.positions[s].shares += amount
                v = state[s]
                v["last"] = op
                v["parts"][j] = [amount, price - 2 * unit]
                if not separate:
                    limit = max(stop for _, stop in v["parts"].values())
                    for leg in v["parts"].values():
                        leg[1] = limit
        for s in state:
            mark = float(bars[index, si[s], 1])
            if mark and s not in dead:
                acct.marks[s] = mark
        ent.close(day)
        prev = acct.equity
        curve.append((d, prev, acct.cash, acct.receivable, len(state)))
        for s in (pool | state.keys()) - dead:
            op, close_px, atr, exit_low = bars[index, si[s]].tolist()
            if not op or s in sales or s in new:
                continue
            if s not in state:
                if atr and s != exclude:
                    new[s] = [prev, atr, d]
            else:
                v = state[s]
                ids = {i for i, leg in v["parts"].items() if leg[1] >= close_px}
                if exit_low or 1 in ids:
                    sales[s] = set(v["parts"])
                elif ids:
                    sales[s] = ids
                elif (
                    s in pool
                    and not v["done"]
                    and len(v["parts"]) < len(weights)
                    and close_px >= v["last"] * 1.0005 + v["atr"] / 2
                ):
                    more[s] = d
    if folder is None:
        return curve, orders, sells
    err = 0.0
    for (d, nav, cash, due, n), r in zip(
        curve, read(folder / "curve.csv.gz"), strict=True
    ):
        assert d == r["date"] and n == int(r["count"])
        close(due, r["recv"])
        err = max(err, abs(float(r["equity"]) - nav), abs(float(r["cash"]) - cash))
    assert err < 0.001, (key, scheme, err)
    nf = 0
    for (day, s, j, n, sig, why, atr, e), r in zip(
        orders, read(folder / "orders.csv.gz"), strict=True
    ):
        assert (day, s, j, n, sig, why) == (
            r["date"],
            r["symbol"],
            int(r["layer"]),
            int(r["shares"]),
            r["signal"],
            r["status"],
        ), (key, scheme, day, s, j, n, why, r)
        close(atr, r["N"])
        close(e, r["E"])
        nf += int(n > 0 and j > 1)
    for x, r in zip(sells, read(folder / "sales.csv.gz"), strict=True):
        assert x == (
            r["date"],
            r["symbol"],
            r["layers"],
            int(r["shares"]),
            int(r["remaining"]),
        )
    return dict(
        key=key,
        scheme=scheme,
        days=len(curve),
        attempts=len(orders),
        add_fills=nf,
        sells=len(sells),
        resizes=realloc,
        max_difference=err,
    )


if __name__ == "__main__":
    k = sys.argv[1]
    for scheme in sys.argv[2:]:
        f = OUT / k / scheme
        result = check(k, scheme, folder=f)
        write(f / "verified.csv", [result])
        print(result)
