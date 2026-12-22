"""Paired comparisons use the same sampled trading days for all four books."""

from collections import Counter
from itertools import combinations
from pathlib import Path
import sys
import json
import numpy as np
from studies.manage import digest, verify
from vnpy_research.random_control import read
from vnpy_research.reporting import write_csv, write_json

CONTRASTS = {
    "D-B": [0, -1, 0, 1],
    "D-C": [0, 0, -1, 1],
    "B-A": [-1, 1, 0, 0],
    "C-A": [-1, 0, 1, 0],
    "D-A": [-1, 0, 0, 1],
    "interaction": [1, -1, -1, 1],
}
BLOCKS = (60, 20, 120)
DRAWS = 5000
SEED = 20261219


def sharpe(r):
    return np.sqrt(252) * r.mean(axis=0) / r.std(axis=0, ddof=1)


def interval(r, period, block):
    # Sufficient statistics for each circularly sampled block, including the
    # truncated last block. Sample standard deviations use n-1.
    n = len(r)
    rng = np.random.default_rng([SEED, n, block])
    m = (n + block - 1) // block
    idx = rng.integers(n, size=(DRAWS, m))
    lengths = np.full(m, block)
    lengths[-1] = n - (m - 1) * block
    extended = np.concatenate((r, r[:block]), axis=0)

    def sums(values):
        cs = np.vstack((np.zeros((1, r.shape[1])), values.cumsum(axis=0)))
        return (cs[idx + lengths] - cs[idx]).sum(axis=1)

    mean = sums(extended) / n
    sd = np.sqrt((sums(extended**2) - n * mean**2) / (n - 1))
    samples = mean / sd * np.sqrt(252)
    test_idx = ((idx[0, :, None] + np.arange(block)) % n).ravel()[:n]
    np.testing.assert_allclose(samples[0], sharpe(r[test_idx]), atol=1e-10)
    result = []
    for name, coeff in CONTRASTS.items():
        low, high = np.quantile(samples @ coeff, [0.025, 0.975])
        result.append(
            dict(
                period=period,
                comparison=name,
                block=block,
                draws=DRAWS,
                delta=sharpe(r) @ coeff,
                low=low,
                high=high,
            )
        )
    return result


def performance(levels, returns):
    dd = levels / np.maximum.accumulate(levels) - 1
    ratio = levels[-1] / levels[0]
    return dict(
        days=len(returns),
        opening=levels[0],
        end=levels[-1],
        total=ratio - 1,
        annual=ratio ** (252 / len(returns)) - 1,
        sharpe=sharpe(returns),
        drawdown=dd.min(),
        vol=returns.std(ddof=1) * np.sqrt(252),
    )


def rolling(days, returns):
    return [
        (days[i], sharpe(returns[i - 755 : i + 1]))
        for i in range(755, len(days))
        if i + 1 == len(days) or days[i][:7] != days[i + 1][:7]
    ]


def main(run):
    assert __debug__ and run.resolve().parent == Path("results/cn_cross").resolve()
    assert json.loads((run / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    assert len(read(run / "controls.csv")) == 18
    out = run / "metrics"
    out.mkdir()
    design = json.loads((run / "design.json").read_bytes())
    write_json(
        out / "method.json",
        dict(
            blocks=BLOCKS,
            seed=SEED,
            draws=DRAWS,
            order="ABCD",
            contrasts=CONTRASTS,
            script=digest(Path(__file__)),
        ),
    )
    periods, annual, windows, paired, nav, common = [], [], [], [], [], []
    dates = None
    for tag in design["scenarios"]:
        matrix = []
        buys = {}
        for key in "ABCD":
            path = run / "accounts" / tag / key
            curve = read(path / "equity_curve.csv")
            trades = read(path / "trades.csv")
            orders = read(path / "orders.csv")
            sm = json.loads((path / "summary.json").read_bytes())
            days = [v["time"][:10] for v in curve]
            assert days == sorted(set(days)) and len(days) == 2417
            if dates is None:
                dates = days
            assert dates == days and dates[-1201] == "2021-12-31"
            levels = np.array([1e7, *[float(v["equity"]) for v in curve]])
            usage = np.array([float(v["market_value"]) for v in curve]) / levels[1:]
            balance = np.array(
                [
                    sum(float(v[x]) for x in ["market_value", "cash", "receivable"])
                    for v in curve
                ]
            )
            np.testing.assert_allclose(balance, levels[1:], rtol=0, atol=1e-6)
            np.testing.assert_allclose(
                sum(float(v["net_pnl"]) for v in trades),
                levels[-1] - levels[0],
                rtol=0,
                atol=1e-5,
            )
            r = np.diff(levels) / levels[:-1]
            matrix.append(r)
            buys[key] = {(t["symbol"], t["entry_time"][:10]) for t in trades}
            assert len(buys[key]) == len(trades)
            if tag == "base":
                for i, day in enumerate(days):
                    if key == "A":
                        nav.append(dict(day=day))
                    nav[i][key] = levels[i + 1] / levels[0]
                for year in sorted(set(x[:4] for x in days)):
                    indices = [i for i, d in enumerate(days) if d.startswith(year)]
                    first, stop_at = indices[0], indices[-1] + 1
                    annual.append(
                        dict(
                            year=year,
                            case=key,
                            **performance(
                                levels[first : stop_at + 1], r[first:stop_at]
                            ),
                        )
                    )
            for period, start, stop in [
                ("all", 0, len(r)),
                ("pre", 0, len(r) - 1200),
                ("post", len(r) - 1200, len(r)),
            ]:
                ret = r[start:stop]
                stats = performance(levels[start : stop + 1], ret)
                if period == "all":
                    np.testing.assert_allclose(
                        [
                            stats["annual"] * 100,
                            stats["sharpe"],
                            stats["drawdown"] * 100,
                        ],
                        [sm["annualized_pct"], sm["sharpe"], sm["max_drawdown_pct"]],
                        rtol=0,
                        atol=1e-9,
                    )
                win = rolling(days[start:stop], ret)
                passed = sum(sh > 1 for _, sh in win)
                if tag == "base":
                    windows.extend(
                        dict(period=period, case=key, day=d, sharpe=sh) for d, sh in win
                    )

                def inside(x, first=days[start], last=days[stop - 1]):
                    return first <= x[:10] <= last

                fees = sum(
                    float(o["commission"])
                    for o in orders
                    if o["time"] and inside(o["time"])
                )
                buys_in = sum(inside(v["entry_time"]) for v in trades)
                os = Counter(
                    o["reason"]
                    for o in orders
                    if o["side"] == "BUY" and inside(o["signal_time"])
                )
                closed = [
                    t for t in trades if t["exit_time"] and inside(t["exit_time"])
                ]
                periods.append(
                    dict(
                        scenario=tag,
                        period=period,
                        case=key,
                        **stats,
                        hits=passed,
                        windows=len(win),
                        rate=passed / len(win),
                        usage=usage[start:stop].mean(),
                        buys=buys_in,
                        partial=os["cash_limited"],
                        rejected=os["insufficient_cash"],
                        closed=len(closed),
                        win_rate=sum(float(t["net_pnl"]) > 0 for t in closed)
                        / len(closed),
                        commission=fees,
                    )
                )
        if tag == "base":
            matrix = np.column_stack(matrix)
            for period, start in [("all", 0), ("post", len(dates) - 1200)]:
                for block in BLOCKS:
                    paired.extend(interval(matrix[start:], period, block))
                for a, b in combinations("ABCD", 2):
                    x, y = [
                        {k for k in buys[key] if k[1] >= dates[start]} for key in (a, b)
                    ]
                    common.append(
                        dict(
                            period=period,
                            left=a,
                            right=b,
                            same=len(x & y),
                            left_only=len(x - y),
                            right_only=len(y - x),
                            jaccard=len(x & y) / len(x | y),
                        )
                    )
    for name, rows in [
        ("periods", periods),
        ("annual", annual),
        ("windows", windows),
        ("bootstrap", paired),
        ("normalized", nav),
        ("overlap", common),
    ]:
        write_csv(out / (name + ".csv"), rows)
    print("Checked and scored", len(periods), "periods", len(paired), "intervals")
    for row in periods:
        if row["scenario"] == "base" and row["period"] != "pre":
            print(
                row["case"],
                row["period"],
                *[
                    round(row[k], 5)
                    for k in [
                        "annual",
                        "sharpe",
                        "drawdown",
                        "hits",
                        "windows",
                        "usage",
                        "buys",
                    ]
                ],
            )
    for row in paired:
        if row["block"] == 60:
            print(row)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
