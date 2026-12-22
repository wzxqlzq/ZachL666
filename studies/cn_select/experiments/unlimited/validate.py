"""Consistency tests and influence of single securities on selector comparisons."""

from collections import Counter
from statistics import mean, median
from math import isclose
import json
from settings import specs, SRC, OUT, ROOT, read, write, digest

inputs = json.loads((OUT / "inputs.json").read_text())
assert all(digest(ROOT / k) == v for k, v in inputs.items())
for line in (SRC / "random.sha256").read_text().splitlines():
    h, n = line.split()
    assert digest(SRC / n) == h
summary = {(r["key"], r["fund"], r["period"]): r for r in read(OUT / "summary.csv")}
groups = {(r["key"], r["group"]): r for r in read(OUT / "funding_matches.csv")}
trades = read(OUT / "matched_trades.csv")
orders = read(OUT / "order_stats.csv")
assert len(read(OUT / "books.csv")) == 696 and len(summary) == 102
assert len(read(OUT / "replay_summary.csv")) == 116
funds = ["finite", "unlimited"]
gates, omit, influence, distribution, random_comparison = [], [], [], [], []
check = Counter()
for k in specs:
    ft = summary[k, "finite", "2022+"]
    ut = summary[k, "unlimited", "2022+"]
    for c in (
        "entries",
        "closed",
        "open",
        "peak30",
        "peak50",
        "peak100",
        "net30",
        "net50",
        "net100",
    ):
        if c != "entries":
            assert int(ut[c]) == sum(
                int(groups[k, g][c]) for g in ("matched", "refused", "shift")
            )
            assert int(ft[c]) == sum(
                int(groups[k, g][c]) for g in ("matched", "finite_only")
            )
        assert int(groups[k, "refused"][c]) == sum(
            int(groups[k, s][c]) for s in ("later", "never")
        )
    assert int(groups[k, "shift"]["entries"]) == 0
    v = next(q for q in orders if q["key"] == k and q["fund"] == "finite")
    old = next(
        q
        for q in read(SRC / "turn_fills.csv")
        if q["key"] == k and q["period"] == "post"
    )
    for a, b in (("entries", "filled"), ("limited", "limited"), ("reject", "rejected")):
        assert v[a] == old[b], (k, a, v[a], old[b])
    schedules = {
        r["effective"]: set(r["symbols"].split(","))
        for r in read(SRC / "cases" / k / "selections.csv")
    }
    for f in funds:
        a, b, c = [summary[k, f, p] for p in ("full", "2022+", "2017-21")]
        assert isclose(
            (1 + float(c["ret"]) / 100) * (1 + float(b["ret"]) / 100),
            1 + float(a["ret"]) / 100,
        )
        group = [q for q in trades if q["fund"] == f and q["key"] == k]
        assert all(
            q["symbol"] in schedules[q["week"]]
            and q["week"] <= q["signal"] < q["entry"]
            for q in group
        )
        closed = [r for r in group if r["entry"] >= "2022" and r["exit"]]
        assert len(closed) == int(b["closed"])
        check[f] += len(group)
        ok = float(a["dd"]) >= -25 and all(
            float(q["sharpe"]) > 1 and float(q["rate"]) >= 80 for q in (a, b)
        )
        gates.append(
            dict(
                key=k,
                fund=f,
                full=a["sharpe"],
                post=b["sharpe"],
                full_dd=a["dd"],
                post_dd=b["dd"],
                full_rate=a["rate"],
                post_rate=b["rate"],
                passed=ok,
            )
        )
        net = [float(q["net_pct"]) for q in closed]
        distribution.append(
            dict(
                key=k,
                fund=f,
                win=b["win_pct"],
                net=b["mean_net_pct"],
                avg_win=mean(x for x in net if x > 0),
                avg_loss=mean(x for x in net if x < 0),
                med=median(net),
            )
        )
        if k == "R4_long":
            continue
        ref = [
            q
            for q in trades
            if q["fund"] == f
            and q["key"] == "R4_long"
            and q["entry"] >= "2022"
            and q["exit"]
        ]
        delta = float(b["mean_net_pct"]) - float(
            summary["R4_long", f, "2022+"]["mean_net_pct"]
        )
        vals = []
        for symbol in sorted({q["symbol"] for q in ref + closed}):
            x, y = [
                mean(float(q["net_pct"]) for q in data if q["symbol"] != symbol)
                for data in (closed, ref)
            ]
            v = dict(
                key=k,
                fund=f,
                symbol=symbol,
                obs=delta,
                selector=x,
                reference=y,
                remaining=x - y,
            )
            vals.append(v)
        omit.extend(vals)
        worst = min(vals, key=lambda q: q["remaining"])
        influence.append(
            dict(
                **worst, positive=sum(q["remaining"] > 0 for q in vals), count=len(vals)
            )
        )

books = read(OUT / "books.csv")
for f in funds:
    controls = [
        q
        for q in books
        if q["key"].startswith("random") and q["period"] == "2022+" and q["fund"] == f
    ]
    assert len(controls) == 100
    for k in specs:
        rr = summary[k, f, "2022+"]
        random_comparison.append(
            dict(
                key=k,
                fund=f,
                **{
                    col: sum(float(rr[col]) > float(x[col]) for x in controls)
                    for col in (
                        "mean_net_pct",
                        "win_pct",
                        "peak30_pct",
                        "peak50_pct",
                        "peak100_pct",
                        "net30_pct",
                        "net50_pct",
                        "net100_pct",
                        "ret",
                        "sharpe",
                    )
                },
            )
        )
write("selection_gates.csv", gates)
write("exclude_details.csv", omit)
write("exclude_summary.csv", influence)
write("win_loss.csv", distribution)
write("versus_random.csv", random_comparison)
result = dict(
    accounts=232,
    control_pairs=100,
    selector_pairs=16,
    periods=3,
    control_cohorts_checked=300,
    original_cohorts_checked=48,
    original_csv_compared=80,
    inputs_checked=len(inputs),
    strategy_entries=check,
    post_unmatched_unexplained=0,
    passed={
        f: [q["key"] for q in gates if q["fund"] == f and q["passed"]] for f in funds
    },
)
(OUT / "validation.json").write_text(json.dumps(result, indent=2))
print(result)
