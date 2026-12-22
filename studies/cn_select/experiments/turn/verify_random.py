"""Recompute the trade-level rates from 100 archived or freshly replayed CN_10 paths."""

from settings import read, write, SRC, ROOT, BASE
from trade_review import detail, metrics
from pathlib import Path
from math import isclose
import sys

hist = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "replay"
ref = read(BASE / "CN_10_trials.csv")
stats = {(t["selector"], t["period"]): t for t in read(SRC / "random_metrics.csv")}
check = []
for i in range(1, 101):
    trades = read(hist / f"{i}.csv")
    t = ref[i - 1]
    assert int(t["trial"]) == i and int(t["closed"]) + int(t["open"]) == len(trades)
    assert isclose(
        1e7 + sum(float(q["net_pnl"]) for q in trades),
        float(t["final_equity"]),
        rel_tol=1e-10,
    )
    values = [detail(q) for q in trades]
    for period in ["full", "2017-21", "2022+"]:
        m = metrics(i, values, period)
        target = stats[str(i), period]
        for col in [
            "closed",
            "open",
            *[f"{j}{p}" for j in ["peak", "net"] for p in [30, 50, 100]],
            *[f"{j}{p}_pct" for j in ["peak", "net"] for p in [30, 50, 100]],
        ]:
            assert isclose(float(m[col]), float(target[col]), abs_tol=1e-9), (
                i,
                period,
                col,
                target[col],
                m[col],
            )
        check.append(m)
write("verified_random_hits.csv", check)
print("100 paths and 300 trade groups verified")
