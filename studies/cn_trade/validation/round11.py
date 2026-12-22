"""Net-of-debt metrics, concentration, comparisons and paired return blocks."""

import json
import sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round11 import verify
from studies.cn_trade.validation.audit_round11 import SPECS, equal
from studies.cn_trade.validation.round1 import rows, save, START
from studies.cn_trade.validation.round10 import report
from studies.cn_trade.validation.stability_round4 import sample_scores

PAIRS = (
    ("C", "Half"),
    ("D", "Quarter"),
    ("D", "C"),
    ("C3", "C"),
    ("C3", "Half"),
    ("Quarter", "Half"),
)


def grouped(path):
    out = defaultdict(list)
    for row in rows(path):
        out[row["case"]].append(row)
    return out


def summarize(run, case, ds, ps, attempts):
    folder = run / "accounts" / case
    meta = json.loads((folder / "summary.json").read_bytes())
    orders = rows(folder / "orders.csv")
    dates = [r["date"] for r in ds]
    assert len(dates) == 2417 and dates == sorted(set(dates))
    assert dates[dates.index("2022-01-04") - 1] == "2021-12-31"
    nav = np.array([START] + [float(r["equity"]) for r in ds])
    rates = np.diff(nav) / nav[:-1]
    credit = case.endswith("_U")
    rule, group = case.removesuffix("_U").split("_")
    risk, gap, start = SPECS[group]
    for tag, i in (("all", 0), ("post", dates.index("2022-01-04"))):
        data = ds[i:]

        def col(k, data=data):
            return np.array([float(r[k]) for r in data])

        perf = report(case, tag, dates, ds, ps, orders, attempts)
        debt = col("debt")
        if credit:
            assert not any(
                perf[k]
                for k in (
                    "entry_reject",
                    "entry_partial",
                    "add_cash_fail",
                    "add_partial",
                )
            )
        else:
            assert max(debt) == 0
        equal(sum(float(r["net"]) for r in ps), nav[-1] - START, 0.01)
        if not i:
            for field, name, scale in (
                ("closing", "final_equity", 1),
                ("annual", "annualized_pct", 100),
                ("sharpe", "sharpe", 1),
                ("drawdown", "max_drawdown_pct", 100),
                ("commission", "commission", 1),
                ("usage", "average_usage_pct", 100),
            ):
                equal(
                    perf[field] * scale,
                    meta[name],
                    0.001 if scale == 1 and field != "sharpe" else 1e-8,
                )
        ratios = debt / col("equity")
        median = np.median(col("positions"))
        # Spot check that the point-in-time signed equity is the denominator.
        assert (
            np.max(
                np.abs(
                    col("cash") + col("market_value") + col("receivable") - nav[i + 1 :]
                )
            )
            < 1e-4
        )
        yield (
            dict(
                case=case,
                period=tag,
                closing=perf["closing"],
                annual=perf["annual"],
                sharpe=perf["sharpe"],
                drawdown=perf["drawdown"],
                financing="unlimited" if credit else "finite",
                exit_rule=rule,
                group=group,
                risk_budget=risk,
                interval_N=gap,
                raise_from=start or "",
                positions_avg=col("positions").mean(),
                positions_median=median,
                effective_avg=col("effective").mean(),
                top1_avg=col("top1").mean(),
                top3_avg=col("top3").mean(),
                effective_median=np.median(col("effective")),
                weight_avg=col("weight").mean(),
                usage=perf["usage"],
                usage_max=col("usage").max(),
                debt_days=np.count_nonzero(debt > 0),
                debt_avg=debt.mean(),
                debt_max=debt.max(),
                debt_end=debt[-1],
                debt_ratio_max=ratios.max(),
                debt_ratio_avg=ratios.mean(),
                min_equity=col("equity").min(),
                ann_vol=rates[i:].std(ddof=1) * np.sqrt(252),
                **{
                    k: v
                    for k, v in perf.items()
                    if k
                    not in (
                        "case",
                        "period",
                        "closing",
                        "annual",
                        "sharpe",
                        "drawdown",
                        "usage",
                    )
                },
            ),
            rates[i:],
        )


def main(run):
    verify(run)
    snap(
        run,
        "validation/round11.py",
        "validation/round10.py",
        "experiments/round10.py",
        "validation/stability_round4.py",
        "strategies/round3.py",
        "strategies/round4.py",
    )
    reports = []
    pairs = []
    attempts = grouped(run / "add_attempts.csv")
    for rule in ("S0", "F10"):
        ds = grouped(run / f"daily_{rule}.csv")
        ps = grouped(run / f"positions_{rule}.csv")
        for suffix in ("", "_U"):
            stats = defaultdict(dict)
            rates = defaultdict(dict)
            for g in ("Half", "C", "Quarter", "D", "C3"):
                name = rule + "_" + g + suffix
                for r, series in summarize(
                    run, name, ds[name], ps[name], attempts[name]
                ):
                    reports.append(r)
                    stats[r["period"]][g] = r
                    rates[r["period"]][g] = series
            for tag, variants in stats.items():
                labels = list(variants)
                matrix = np.column_stack(list(rates[tag].values()))
                draws = sample_scores(matrix, 60, dict(draws=5000, seed=20261220))
                for a, b in PAIRS:
                    left, right = variants[a], variants[b]
                    low, high = np.quantile(
                        draws[:, labels.index(a)] - draws[:, labels.index(b)],
                        [0.025, 0.975],
                    )
                    fields = (
                        "annual",
                        "sharpe",
                        "drawdown",
                        "positions_avg",
                        "effective_avg",
                        "top1_avg",
                        "top3_avg",
                        "weight_avg",
                        "usage",
                        "ann_vol",
                        "debt_ratio_avg",
                    )
                    pairs.append(
                        dict(
                            case=left["case"],
                            base=right["case"],
                            period=tag,
                            **{k: left[k] - right[k] for k in fields},
                            sharpe_low=low,
                            sharpe_high=high,
                        )
                    )
        del ds, ps
    assert len(reports) == 40 and len(pairs) == 48
    save(run / "summary.csv", reports)
    save(run / "contrasts.csv", pairs)
    print(len(reports), "verified summaries", len(pairs), "paired contrasts")


if __name__ == "__main__":
    from studies.cn_trade.validation.mix_round11 import main as compare_breadth

    run = Path(sys.argv[1])
    main(run)
    compare_breadth(run)
