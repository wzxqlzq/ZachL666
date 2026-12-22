"""Two-period portfolio, profit giveback and matched-entry audit."""

from bisect import bisect_left, bisect_right
from collections import Counter
import json
from math import sqrt
from pathlib import Path
import shutil
from statistics import mean
import sys
import numpy as np
from studies.cn_trade.validation.round1 import (
    rows,
    save,
    same,
    metrics,
    activity,
    REF,
    START,
    ROOT,
)


def stats(trades):
    x = [r for r in trades if r["status"] == "CLOSED"]
    assert x

    def total(field):
        return sum(float(t[field]) for t in x)

    positive = sum(max(float(t["net"]), 0) for t in x)
    same(total("peak") - total("lost"), positive)
    same(total("close_peak") - total("close_lost"), positive)
    assert all(0 <= float(t["lost"]) <= float(t["peak"]) for t in x)
    big = [r for r in x if float(r["peak_ret"]) >= 0.3]
    return dict(
        closed=len(x),
        float_up=sum(float(t["peak"]) > 0 for t in x),
        peak_pnl=total("peak"),
        gross_wins=positive,
        lost=total("lost"),
        ratio=total("lost") / total("peak"),
        close_ratio=total("close_lost") / total("close_peak"),
        avg_lost=total("lost_pp") / len(x),
        avg_ret=total("ret") / len(x),
        avg_hold=total("days") / len(x),
        peak30=len(big),
        keep30=sum(float(t["ret"]) >= 0.3 for t in big),
        lost30=sum(float(t["lost"]) for t in big) / sum(float(t["peak"]) for t in big)
        if big
        else None,
        ended_red=sum(float(t["net"]) <= 0 for t in big),
    )


def boot(r, block):
    # Paired circular block bootstrap. Use cumulative sums to avoid materializing paths.
    n = len(r)
    count = 5000
    rng = np.random.default_rng(20261219)
    sizes = np.array([block] * (n // block) + ([n % block] if n % block else []))
    starts = rng.integers(0, n, (count, len(sizes)))

    def summed(x):
        acc = np.r_[0.0, np.cumsum(np.r_[x, x[:block]])]
        return (acc[starts + sizes] - acc[starts]).sum(axis=1)

    def scores(x):
        a = summed(x)
        return a / n * sqrt(252) / np.sqrt((summed(x * x) - a * a / n) / (n - 1))

    base = scores(r[:, 0])
    for j in range(1, 9):
        diff = scores(r[:, j]) - base
        lower, upper = np.quantile(diff, [0.025, 0.975])
        yield dict(case=f"S{j}", block=block, lo=lower, hi=upper)


def validate(folder, key, eligible, curve):
    orders = rows(folder / "orders.csv")
    signals = rows(folder / "signals.csv")
    d = {a["time"][:10]: float(a["equity"]) for a in curve}
    for s, o in zip(signals, orders, strict=True):
        sym = s["symbol"]
        day = s["time"][:10]
        assert (sym, s["side"], s["time"]) == (o["symbol"], o["side"], o["signal_time"])
        same(float(s["equity"]), d[day])
        if s["side"] == "BUY":
            assert sym in eligible(day) and s["reason"] == "breakout"
            assert float(s["price"]) > float(s["channel"])
            same(float(s["risk"]), d[day] * 0.01)
            same(float(s["stop_distance"]), 2 * float(s["atr"]))
            assert (
                int(s["requested"])
                == int((d[day] * 0.01) / (2 * float(s["atr"])) / 100) * 100
            )
        if o["status"] == "FILLED":
            assert o["time"][:10] > day
            if s["side"] == "BUY":
                assert sym in eligible(o["time"][:10])
            price = float(o["fill_price"])
            same(
                price,
                float(o["open_price"]) * (1.0005 if s["side"] == "BUY" else 0.9995),
            )
            same(float(o["commission"]), price * int(o["filled"]) * 0.0005)
    return orders, dict(Counter(s["reason"] for s in signals))


def main(run):
    assert __debug__ and run.resolve().parent == ROOT.resolve()
    design = json.loads((run / "design.json").read_bytes())
    keys = list(design["exits"])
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
            if tag.isdecimal():
                yearly.append(dict(case=k, year=tag, **stat, **stats(trades)))
                continue
            matched_ids = [
                x for x in indices if left <= fixed["S0"][x]["entry"] <= right
            ]
            common = [fixed[k][x] for x in matched_ids]
            ref = [fixed["S0"][x] for x in matched_ids]
            gains = [
                float(t["ret"]) - float(b["ret"])
                for t, b in zip(common, ref, strict=True)
            ]
            cohort = [t for t in fixed[k] if left <= t["entry"] <= right]
            matched.append(
                dict(
                    case=k,
                    period=tag,
                    base_entries=len(cohort),
                    ending_open=sum(r["status"] == "OPEN" for r in cohort),
                    **stats(common),
                    advantage=mean(gains),
                    better=sum(v > 1e-10 for v in gains),
                    worse=sum(v < -1e-10 for v in gains),
                )
            )
            accounts.append(
                dict(
                    case=k,
                    period=tag,
                    **stat,
                    **activity(orders, curve[i:j], left, right),
                    **stats(trades),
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
        for block in (20, 60, 120):
            boots.extend(dict(period=tag, **r) for r in boot(returns[i:j], block))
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
    ]:
        save(out / (name + ".csv"), table)
    (out / "audit.json").write_text(json.dumps(flags, indent=2))
    shutil.copyfile(__file__, run / "source/validation/round2.py")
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
                        "advantage",
                    )
                    if f in r
                ),
            )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
