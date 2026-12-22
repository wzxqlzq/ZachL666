"""Two allocations on an identical opening snapshot. Neither is fed back."""

from bisect import bisect_right
from collections import defaultdict
from math import floor, isclose
from settings import OUT, SRC, read, write, specs


def allocate(group, order):
    cash = float(group[0]["available"])
    qty = {}
    index = {}
    for j, r in enumerate(sorted(group, key=order), 1):
        sym = r["symbol"]
        lot = int(r["lot"])
        price = float(r["op"]) * 1.0005
        n = min(int(r["requested"]), floor(cash / (price * 1.0005) / lot) * lot)
        qty[sym] = n
        index[sym] = j
        cash = max(0.0, cash - n * price - n * price * 0.0005)
    return qty, index, cash


def compare():
    batches = defaultdict(list)
    for r in read(OUT / "opening.csv"):
        batches[r["key"], r["mode"], r["day"]].append(r)
    days = []
    detail = []
    summary = []
    for (k, m, d), group in sorted(batches.items()):
        cash = float(group[0]["available"])
        assert len({r["available"] for r in group}) == 1 and len(
            {r["symbol"] for r in group}
        ) == len(group)
        a, ia, ca = allocate(group, lambda x: x["symbol"])
        b, ib, cb = allocate(group, lambda x: (int(x["rank"]), x["symbol"]))
        assert (a if m == "code" else b) == {
            r["symbol"]: int(r["filled"]) for r in group
        }
        assert isclose(
            ca if m == "code" else cb, float(group[0]["end_cash"]), abs_tol=0.0001
        )
        demand = sum(int(r["requested"]) * float(r["op"]) * 1.0005**2 for r in group)
        possible = sum(
            int(r["lot"]) * float(r["op"]) * 1.0005**2 <= cash for r in group
        )
        multi = len(group) > 1
        short = multi and demand > cash
        conflict = short and possible >= 2
        swap = ia != ib
        changed = a != b
        assert not changed or (conflict and swap)
        vals = []
        for r in group:
            s = r["symbol"]
            v = float(r["op"]) * 1.0005
            u = a[s] * v
            t = b[s] * v
            vals.append(
                dict(
                    key=k,
                    mode=m,
                    day=d,
                    symbol=s,
                    signal=r["signal"],
                    week=r["week"],
                    rank=r["rank"],
                    available=cash,
                    requested=r["requested"],
                    price=v,
                    code_pos=ia[s],
                    rank_pos=ib[s],
                    code_qty=a[s],
                    rank_qty=b[s],
                    code_amount=u,
                    rank_amount=t,
                    delta=t - u,
                    change="promoted"
                    if a[s] == 0 < b[s]
                    else "displaced"
                    if b[s] == 0 < a[s]
                    else "up"
                    if t > u
                    else "down"
                    if t < u
                    else "same",
                    conflict=int(conflict),
                    changed=int(changed),
                )
            )
        detail.extend(vals)
        days.append(
            dict(
                key=k,
                mode=m,
                day=d,
                n=len(group),
                available=cash,
                demand=demand,
                standalone=possible,
                multi=int(multi),
                shortage=int(short),
                none=int(short and possible == 0),
                only_one=int(short and possible == 1),
                conflict=int(conflict),
                order_change=int(swap),
                reordered_conflict=int(conflict and swap),
                changed=int(changed),
                orders_changed=sum(a[s] != b[s] for s in a),
                promoted=sum(a[s] == 0 < b[s] for s in a),
                displaced=sum(b[s] == 0 < a[s] for s in a),
                add=sum(max(0, r["delta"]) for r in vals),
                cut=sum(max(0, -r["delta"]) for r in vals),
                net=sum(r["delta"] for r in vals),
                ties=int(len({r["rank"] for r in group}) != len(group)),
                missing=sum(int(r["rank"]) == 99 for r in group),
                different_week=0,
            )
        )
    dates = {
        k: sorted(r["effective"] for r in read(SRC / f"schedules/{k}.csv"))
        for k in specs
    }
    for r in days:
        w = dates[r["key"]]
        actual = w[bisect_right(w, r["day"]) - 1]
        r["different_week"] = sum(
            q["week"] != actual for q in batches[r["key"], r["mode"], r["day"]]
        )
    for k in specs:
        for m in ["code", "rank"]:
            for p in ["2022+", "full"]:
                z = [
                    r
                    for r in days
                    if r["key"] == k
                    and r["mode"] == m
                    and (p == "full" or r["day"] >= "2022")
                ]
                summary.append(
                    dict(
                        key=k,
                        mode=m,
                        period=p,
                        opens=len(z),
                        buys=sum(r["n"] for r in z),
                        **{x: sum(r[x] for r in z) for x in list(z[0])[7:]},
                    )
                )
    write("conflicts.csv", summary)
    write("days.csv", days)
    write("swaps.csv", detail)
    return detail
