"""Audit cap80 accounts, common original entries, and paired changes in Sharpe."""

from bisect import bisect_left, bisect_right
import json
from math import sqrt
from pathlib import Path
from statistics import mean
import sys

import numpy as np
from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.strategies.round3 import CASES, PRIMARY, GAPS, STARTS
from studies.cn_trade.validation.round1 import (
    rows,
    save,
    same,
    metrics,
    activity,
    REF,
    START,
)
from studies.cn_trade.validation.round2 import stats, validate
from studies.manage import digest


def bootstrap(r, keys, plan, block):
    """Apply common circular block indices to every strategy and both controls."""
    n = len(r)
    rng = np.random.default_rng(plan["seed"])
    sizes = np.array([block] * (n // block) + ([n % block] if n % block else []))
    starts = rng.integers(0, n, (plan["draws"], len(sizes)))

    def summed(x):
        acc = np.r_[0.0, np.cumsum(np.r_[x, x[:block]])]
        return (acc[starts + sizes] - acc[starts]).sum(axis=1)

    def scores(x):
        a = summed(x)
        return a / n * sqrt(252) / np.sqrt((summed(x * x) - a * a / n) / (n - 1))

    estimates = {key: scores(x) for key, x in zip(keys, r.T, strict=True)}
    sr = r.mean(axis=0) / r.std(axis=0, ddof=1) * sqrt(252)
    for j, k in enumerate(keys):
        for base in dict.fromkeys(
            ["S0", "F10"] + (["F" + k[-2:]] if k.startswith("A") else [])
        ):
            if k == base:
                continue
            lo, hi = np.quantile(estimates[k] - estimates[base], [0.025, 0.975])
            yield dict(
                case=k,
                control=base,
                block=block,
                diff=sr[j] - sr[keys.index(base)],
                lo=lo,
                hi=hi,
            )


def matched_sample(fixed, indices, key, left, right, tag):
    ids = [i for i in range(256) if left <= fixed["S0"][i]["entry"] <= right]
    common = [fixed[key][i] for i in ids if i in indices]
    cohort = [fixed[key][i] for i in ids]
    result = dict(
        case=key,
        period=tag,
        base_entries=len(cohort),
        ending_open=sum(r["status"] == "OPEN" for r in cohort),
        marked_avg=mean(float(t["ret"]) for t in cohort),
        **stats(common),
    )
    for control in dict.fromkeys(["S0", "F10"]):
        gains = [
            float(fixed[key][i]["ret"]) - float(fixed[control][i]["ret"]) for i in ids
        ]
        result[control + "_diff"] = mean(gains)
        result[control + "_better"] = sum(x > 1e-10 for x in gains)
        result[control + "_worse"] = sum(x < -1e-10 for x in gains)
        result[control + "_changed"] = sum(
            fixed[key][i]["exit"] != fixed[control][i]["exit"] for i in ids
        )
    return result


def exits(trades):
    active = [r for r in trades if r["activated"]]
    return dict(
        **stats(trades),
        activated=len(active),
        activation_rate=len(active) / len(trades),
        stopped=sum(r["reason"] == "fixed_stop" for r in trades),
        channel=sum(r["reason"] == "breakdown" for r in trades),
        trailed=sum(r["reason"] in ("tiered_trail", "percent_trail") for r in trades),
        active_red=sum(float(r["net"]) <= 0 for r in active),
        inactive_days=mean(int(r["days"]) for r in trades if not r["activated"])
        if len(active) < len(trades)
        else None,
    )


def widths(accounts):
    index = {(r["case"], r["period"]): r for r in accounts}
    for p in ("all", "post"):
        for t in STARTS:
            for g in GAPS:
                a, b = f"A{t}_{g:02d}", f"F{g:02d}"
                yield dict(
                    period=p,
                    case=a,
                    control=b,
                    start=t,
                    gap=g,
                    **{
                        k: index[a, p][k] - index[b, p][k]
                        for k in (
                            "annual",
                            "sharpe",
                            "drawdown",
                            "ratio",
                            "close_ratio",
                            "avg_hold",
                            "rejected",
                        )
                    },
                )


def controls(run, accounts):
    previous = run.parent / "004"
    if not previous.exists():
        return {}
    assert (run / "inputs.json").read_bytes() == (previous / "inputs.json").read_bytes()
    old = {(r["case"], r["period"]): r for r in rows(previous / "metrics/accounts.csv")}
    out = {}
    for new, key in {"S0": "S0", "F10": "S5", "F15": "S6", "G2B": "S7"}.items():
        out[new] = {}
        for p in (run / "accounts" / new).iterdir():
            assert digest(p) == digest(previous / "accounts" / key / p.name)
            out[new][p.name] = digest(p)
        assert len(out[new]) == 6
        for r in accounts:
            if r["case"] == new:
                for field in (
                    "annual",
                    "sharpe",
                    "drawdown",
                    "ratio",
                    "close_ratio",
                    "closed",
                ):
                    same(r[field], float(old[key, r["period"]][field]))
    return out


def main(run):
    check(run)
    design = json.loads((run / "design.json").read_bytes())
    keys = list(design["cases"])
    assert keys == list(CASES) and tuple(design["primary"]) == PRIMARY
    dates = [r["time"][:10] for r in rows(REF / "equity_curve.csv")]
    split = bisect_left(dates, "2022")
    assert (len(dates), split, dates[split - 1]) == (2417, 1217, "2021-12-31")
    periods = {"all": (0, len(dates)), "post": (split, len(dates)), "pre": (0, split)}
    for y in range(2017, 2027):
        periods[str(y)] = (bisect_left(dates, str(y)), bisect_left(dates, str(y + 1)))
    selections = rows(REF / "selections.csv")
    weeks = [r["effective"] for r in selections]
    pools = [set(r["symbols"].split(",")) for r in selections]

    def eligible(day):
        return pools[bisect_right(weeks, day) - 1]

    fixed = {k: rows(run / "single" / f"{k}_fixed.csv") for k in keys}
    indices = [
        i for i in range(256) if all(fixed[k][i]["status"] == "CLOSED" for k in keys)
    ]
    assert all(len(f) == 256 for f in fixed.values())
    accounts = []
    matched = []
    yearly = []
    flags = {}
    matrix = []
    for k in keys:
        folder = run / "accounts" / k
        curve = rows(folder / "equity_curve.csv")
        assert [r["time"][:10] for r in curve] == dates
        for r in curve:
            same(
                sum(float(r[f]) for f in ("cash", "market_value", "receivable")),
                float(r["equity"]),
            )
        nav = np.array([START] + [float(r["equity"]) for r in curve])
        matrix.append(nav)
        orders, flags[k] = validate(folder, k, eligible, curve)
        summary = json.loads((folder / "summary.json").read_bytes())
        actual = rows(run / "single" / f"{k}_actual.csv")
        assert len(actual) == summary["closed"] + summary["open"]
        for i, t in enumerate(fixed[k]):
            for f in ("symbol", "entry", "price", "shares"):
                assert t[f] == fixed["S0"][i][f]
        for tag, (i, j) in periods.items():
            left, right = dates[i], dates[j - 1]
            stat = metrics(nav[i : j + 1], dates[i:j])
            if tag == "all":
                same(stat["annual"] * 100, summary["annualized_pct"])
                same(stat["drawdown"] * 100, summary["max_drawdown_pct"])
                same(stat["sharpe"], summary["sharpe"])
            trades = [t for t in actual if left <= t["exit"] <= right]
            assert trades
            if tag.isdecimal():
                yearly.append(dict(case=k, year=tag, **stat, **stats(trades)))
                continue
            matched.append(matched_sample(fixed, indices, k, left, right, tag))
            accounts.append(
                dict(
                    case=k,
                    period=tag,
                    **stat,
                    **activity(orders, curve[i:j], left, right),
                    **exits(trades),
                    carryover=sum(t["entry"] < left for t in trades),
                    ending_open=curve[j - 1]["positions"],
                )
            )
    matrix = np.array(matrix).T
    returns = np.diff(matrix, axis=0) / matrix[:-1]
    daily = [
        dict(day=d, **dict(zip(keys, r, strict=True)))
        for d, r in zip(dates, matrix[1:], strict=True)
    ]
    boots = []
    windows = []
    omit = []
    for tag in ("all", "post"):
        i, j = periods[tag]
        for block in design["bootstrap"]["blocks"]:
            boots.extend(
                dict(period=tag, **r)
                for r in bootstrap(returns[i:j], keys, design["bootstrap"], block)
            )
        for y in sorted({d[:4] for d in dates[i:j]}):
            subset = returns[i:j][[d[:4] != y for d in dates[i:j]]]
            sr = subset.mean(axis=0) / subset.std(axis=0, ddof=1) * sqrt(252)
            omit.append(dict(period=tag, exclude=y, **dict(zip(keys, sr, strict=True))))
        for end in range(i + 756, j + 1):
            if end < j and dates[end - 1][:7] == dates[end][:7]:
                continue
            w = returns[end - 756 : end]
            sr = w.mean(axis=0) / w.std(axis=0, ddof=1) * sqrt(252)
            windows.append(
                dict(
                    period=tag,
                    start=dates[end - 756],
                    end=dates[end - 1],
                    **dict(zip(keys, sr, strict=True)),
                )
            )
    confirmed = controls(run, accounts)
    distinct = len({digest(run / "accounts" / k / "equity_curve.csv") for k in keys})
    print(
        "Cases",
        len(keys),
        "distinct NAVs",
        distinct,
        "entries checked",
        sum(x["buys"] for x in accounts if x["period"] == "all"),
        "common closed",
        len(indices),
    )
    out = run / "metrics"
    out.mkdir()
    for name, table in [
        ("accounts", accounts),
        ("matched", matched),
        ("annual", yearly),
        ("daily", daily),
        ("bootstrap", boots),
        ("rolling", windows),
        ("omit", omit),
        ("widths", list(widths(accounts))),
    ]:
        save(out / (name + ".csv"), table)
    (out / "audit.json").write_text(
        json.dumps(
            dict(signals=flags, controls_004=confirmed, distinct_nav=distinct), indent=2
        )
    )
    snap(run, "validation/round2.py", "validation/round3.py")
    for table in [accounts, matched]:
        for r in table:
            if r["period"] == "pre":
                continue
            print(
                r["case"],
                r["period"],
                r["closed"],
                *(
                    f"{r[f]:.5f}"
                    for f in (
                        "annual",
                        "sharpe",
                        "drawdown",
                        "ratio",
                        "close_ratio",
                        "avg_lost",
                        "avg_ret",
                        "marked_avg",
                        "F10_diff",
                    )
                    if f in r
                ),
            )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
