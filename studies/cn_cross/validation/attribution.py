"""Explain observed cumulative return gaps without assuming interchangeable cash flows."""

from pathlib import Path
import sys
from math import isclose
from vnpy_research.random_control import read
from vnpy_research.reporting import write_csv


def main(run):
    assert __debug__ and run.resolve().parent == Path("results/cn_cross").resolve()
    periods = {
        (r["period"], r["case"]): r
        for r in read(run / "metrics/periods.csv")
        if r["scenario"] == "base"
    }
    ledgers = {k: read(run / "accounts/base" / k / "trades.csv") for k in "ABCD"}
    rows = []
    for period, start in [("all", "2017"), ("post", "2022")]:
        for x, y in [("D", "B"), ("D", "C"), ("B", "A"), ("C", "A")]:
            accounts = []
            for k in (x, y):
                stats = periods[period, k]
                opening = float(stats["opening"])
                data = {
                    (t["symbol"], t["entry_time"][:10]): float(t["net_pnl"]) / opening
                    for t in ledgers[k]
                    if t["entry_time"][:4] >= start
                }
                accounts.append((data, float(stats["total"])))
            (a, ra), (b, rb) = accounts
            common = a.keys() & b.keys()
            shared = sum(a[t] - b[t] for t in sorted(common))
            left = sum(a[t] for t in sorted(a.keys() - common))
            right = sum(b[t] for t in sorted(b.keys() - common))
            carry_a = ra - sum(a.values())
            carry_b = rb - sum(b.values())
            if period == "all":
                assert abs(carry_a) + abs(carry_b) < 1e-10
            delta = shared + left - right + carry_a - carry_b
            assert isclose(delta, ra - rb, abs_tol=1e-10)
            rows.append(
                dict(
                    period=period,
                    contrast=x + "-" + y,
                    left_count=len(a),
                    right_count=len(b),
                    shared_count=len(common),
                    shared_delta=shared,
                    left_only=left,
                    right_only=right,
                    carry_delta=carry_a - carry_b,
                    total_delta=ra - rb,
                )
            )
    write_csv(run / "metrics/contribution.csv", rows)
    print("Historical contribution differences reconciled", len(rows))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
