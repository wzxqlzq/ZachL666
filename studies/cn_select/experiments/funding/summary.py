"""Only count a repeat rejection once within the originally rejected trade's lifetime."""

import csv
import os
import json
from pathlib import Path
from statistics import mean, median
from collections import Counter

root = Path(os.environ["FUNDING_RUN"])


def rows(p):
    with (root / p).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def save(name, data):
    with (root / "output" / name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)


tape = rows("output/all_orders_tracked.csv")
episodes = []
results = []
for k in json.loads((root / "plan.json").read_text())["keys"]:
    start = "2022-01-04"
    src = "input/" + k + "/"
    path = [q for q in rows(src + "equity_curve.csv") if q["time"] >= start]
    sig = {
        (q["symbol"], q["time"][:10]): q
        for q in rows(src + "signals.csv")
        if q["side"] == "BUY"
    }
    items = [r for r in tape if r["key"] == k]
    fills = [r for r in items if r["kind"] != "rejected"]
    same = Counter(r["entry"] for r in fills)
    last = {}
    for q in items:
        t = q["entry"]
        s = q["symbol"]
        if q["kind"] != "rejected" or t < last.get(s, ""):
            continue
        last[s] = q["exit"] or "9999"
        late = next(
            (r for r in fills if r["symbol"] == s and t < r["entry"] < last[s]), None
        )
        episodes.append(
            dict(
                **q,
                later=late["entry"] if late else "",
                later_weight=late["weight"] if late else "",
                other_buys=same[t],
            )
        )
    reject = [q for q in episodes if q["key"] == k and q["entry"] >= start]
    current = [q for q in items if q["entry"] >= start]
    requested = [sig[q["symbol"], q["signal"]] for q in current]
    weights = [
        100 * float(q["price"]) * int(q["requested"]) / float(q["equity"])
        for q in requested
    ]
    active = [q for q in current if q["kind"] != "rejected"]
    kinds = Counter(q["kind"] for q in current)
    print(
        k,
        "cash rejection structure",
        len(reject),
        Counter((bool(q["exit"]), bool(q["later"])) for q in reject),
    )
    stats = dict(
        key=k,
        usage=mean(float(q["usage_pct"]) for q in path),
        days_95=sum(float(q["usage_pct"]) >= 95 for q in path),
        days_flat=sum(float(q["positions"]) == 0 for q in path),
        positions=mean(float(q["positions"]) for q in path),
        target_med=median(weights),
        over20=sum(x > 20 for x in weights),
        buys=len(current),
        full=kinds["full"],
        partial=kinds["partial"],
        tiny=sum(float(q["weight"]) < 1 for q in active),
        rejected=kinds["rejected"],
        distinct=len(reject),
        same_day=sum(q["other_buys"] > 0 for q in reject),
        single_day_no_fill=sum(q["other_buys"] == 0 for q in reject),
        later=sum(bool(q["later"]) for q in reject),
    )
    for name, z in [
        ("actual", active),
        ("hypothetical", reject),
        ("missed", [r for r in reject if not r["later"]]),
        ("late", [r for r in reject if r["later"]]),
    ]:
        closed = [r for r in z if r["exit"]]
        stats[name + "_closed"] = len(closed)
        stats[name + "_net"] = mean(float(q["net"]) for q in closed)
        stats[name + "_median"] = median(float(q["net"]) for q in closed)
        stats[name + "_win"] = 100 * mean(float(q["net"]) > 0 for q in closed)
        for pct in [30, 50, 100]:
            stats[name + "_" + str(pct)] = sum(float(q["peak"]) >= pct for q in closed)
    print(
        {
            field: round(v, 4) if isinstance(v, float) else v
            for field, v in stats.items()
        }
    )
    results.append(stats)
save("episodes.csv", episodes)
save("funding.csv", results)
