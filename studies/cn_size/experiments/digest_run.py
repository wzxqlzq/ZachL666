"""Compact comparisons from saved ledgers only. No strategy or selection changes."""

import numpy as np
from common import BP, args, close, read, save
from metrics import pc, perf, tot

a = args()
run = a.run
m = {(int(t["bp"]), t["period"]): t for t in read(run / "metrics.csv")}
tape = read(run / "trades.csv")
daily = read(run / "daily.csv")
tech = read(run / "technical.csv")
w = read(run / "winners.csv")
h = read(run / "cash_episodes.csv")
splits = []
weights = []
big = []
attr = []
for b in BP:
    days = [t for t in daily if int(t["bp"]) == b]
    for start, end in [(2017, 2021), (2022, 2024), (2025, 2026)]:
        q = [i for i, t in enumerate(days) if start <= int(t["day"][:4]) <= end]
        seed = float(days[q[0] - 1]["equity"]) if q[0] > 0 else 1e7
        s = perf(np.array([seed] + [float(days[i]["equity"]) for i in q]))
        splits.append(
            dict(bp=b, start_day=days[q[0]]["day"], end_day=days[q[-1]]["day"], **s)
        )
        print(
            b,
            start,
            *[round(s[k], 3) for k in ["cumulative", "annual", "sharpe", "dd"]],
        )
    for p, cut in [("full", "2017"), ("2022+", "2022")]:
        seed = float(m[b, p]["start"])
        done = [
            t for t in tape if t["entry"] >= cut and t["exit"] and int(t["bp"]) == b
        ]
        for n in [30, 50, 100]:
            row = next(
                t
                for t in w
                if t["period"] == p and int(t["bp"]) == b and int(t["threshold"]) == n
            )
            hits = [t for t in done if float(t["peak_pct"]) >= n - 1e-9]
            assert len(hits) == int(row["trades"])
            close(tot(hits, "invested"), float(row["invested"]))
            high = [t for t in hits if float(t["weight_pct"]) >= 1]
            material = [t for t in hits if float(t["fill_ratio"]) >= 10]
            weights.append(
                dict(
                    period=p,
                    bp=b,
                    threshold=n,
                    total=len(hits),
                    different=len(set(t["symbol"] for t in hits)),
                    non_tiny=len(material),
                    non_tiny_symbols=len(set(t["symbol"] for t in material)),
                    weight_at_least_1pct=len(high),
                    distinct_at_least_1pct=len(set(t["symbol"] for t in high)),
                    invested=tot(hits, "invested"),
                    pnl=tot(hits),
                    contrib=pc(tot(hits), seed),
                )
            )
            if n == 100 and p == "2022+":
                for t in hits:
                    c = pc(float(t["pnl"]), seed)
                    big.append(
                        dict(
                            **t,
                            contribution=c,
                            other_pp=float(m[b, p]["cumulative"]) - c,
                        )
                    )
        for label, predicate in [
            ("under30", lambda x: x < 30),
            ("30to50", lambda x: 30 <= x < 50),
            ("50to100", lambda x: 50 <= x < 100),
            ("over100", lambda x: x >= 100),
        ]:
            g = [t for t in done if predicate(float(t["peak_pct"]))]
            attr.append(
                dict(
                    bp=b,
                    period=p,
                    peak_range=label,
                    closed=len(g),
                    invested=tot(g, "invested"),
                    pnl=tot(g),
                    contrib=pc(tot(g), seed),
                )
            )
        close(
            sum(r["contrib"] for r in attr if r["bp"] == b and r["period"] == p),
            pc(float(m[b, p]["closed_pnl"]), seed),
        )
save(run / "subperiods.csv", splits)
save(run / "funded_winners.csv", weights)
save(run / "doublers_2022.csv", big)
save(run / "exclusive_ranges.csv", attr)
print(
    "2022 cash episodes",
    [(b, sum(int(t["bp"]) == b and t["entry"] >= "2022" for t in h)) for b in BP],
)
