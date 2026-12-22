"""Read exported accounts and independently check returns, orders and risk sizing."""

from bisect import bisect_left, bisect_right
import csv
import json
import math
from pathlib import Path
import shutil
from statistics import mean, stdev
import sys

import numpy as np

from studies.manage import digest

ROOT = Path("results/cn_trade")
REF = ROOT / "reference/cap80_v1"
START = 10_000_000


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save(path, data):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)


def same(a, b):
    assert math.isclose(a, b, rel_tol=1e-11, abs_tol=1e-9), (a, b)


def metrics(nav, days):
    n = len(days)
    rates = np.diff(nav) / nav[:-1]
    r = nav[-1] / nav[0]
    sr = rates.mean() / rates.std(ddof=1) * np.sqrt(252)
    dd = nav / np.maximum.accumulate(nav) - 1
    trough = dd.argmin()
    peak = nav[: trough + 1].argmax()
    recovery = np.flatnonzero(nav[trough:] >= nav[peak])
    # Independent scalar checks with a separate running high and compounded returns.
    high = float(nav[0])
    worst = 0.0
    returns = []
    for a, b in zip(nav[:-1], nav[1:], strict=True):
        returns.append(float(b) / float(a) - 1)
        high = max(high, float(b))
        worst = min(worst, (b - high) / high)
    ann = r ** (252 / n) - 1
    same(ann, math.expm1(math.fsum(map(math.log1p, returns)) * 252 / n))
    same(sr, mean(returns) / stdev(returns) * math.sqrt(252))
    same(dd[trough], worst)
    return dict(
        n=n,
        opening=nav[0],
        closing=nav[-1],
        total=r - 1,
        annual=ann,
        sharpe=sr,
        drawdown=dd[trough],
        peak=days[peak - 1] if peak else "起始权益",
        trough=days[trough - 1],
        recovery=days[trough + recovery[0] - 1] if recovery.size else "期末未修复",
    )


def check_trades(folder, dates, eligible, buy, sell):
    orders = rows(folder / "orders.csv")
    signals = rows(folder / "signals.csv")
    counts = {}
    for s, o in zip(signals, orders, strict=True):
        sym = s["symbol"]
        day = s["time"][:10]
        why = s["reason"]
        counts[why] = counts.get(why, 0) + 1
        assert (sym, s["side"], s["time"]) == (o["symbol"], o["side"], o["signal_time"])
        if s["side"] == "BUY":
            assert sym in eligible(day)
            assert (
                why
                == dict(
                    high55="breakout",
                    high20="breakout",
                    trend="ma_bullish",
                    pullback="pullback",
                    direct="eligible",
                )[buy]
            )
            risk = float(s["risk"])
            same(risk, float(s["equity"]) * 0.01)
            same(float(s["stop_distance"]), 2 * float(s["atr"]))
        else:
            assert why in (
                "fixed_stop",
                "breakdown" if sell == "low20" else "ma_bearish",
            )
        if o["status"] == "FILLED":
            assert o["time"][:10] > day and o["time"][:10] in dates
            if s["side"] == "BUY":
                assert sym in eligible(o["time"][:10])
            price = float(o["fill_price"])
            same(
                price,
                float(o["open_price"]) * (1.0005 if s["side"] == "BUY" else 0.9995),
            )
            same(float(o["commission"]), price * int(o["filled"]) * 0.0005)
    return orders, counts


def activity(orders, curve, left, right):
    fills = [
        o for o in orders if o["status"] == "FILLED" and left <= o["time"][:10] <= right
    ]
    return dict(
        usage=mean(float(r["usage_pct"]) for r in curve) / 100,
        buys=sum(o["side"] == "BUY" for o in fills),
        sells=sum(o["side"] == "SELL" for o in fills),
        partial=sum(o["reason"] == "cash_limited" for o in fills),
        rejected=sum(
            o["reason"] == "insufficient_cash" and left <= o["time"][:10] <= right
            for o in orders
        ),
        commission=sum(float(o["commission"]) for o in fills),
        slippage=sum(
            abs(float(o["fill_price"]) - float(o["open_price"])) * int(o["filled"])
            for o in fills
        ),
    )


def paired_bootstrap(rates, settings):
    # Draw common circular trading-day blocks for T2 and T0, using bounded batches.
    rng = np.random.default_rng(settings["seed"])
    n = len(rates)
    for block in settings["blocks"]:
        diffs = []
        for i in range(0, settings["resamples"], 100):
            size = min(100, settings["resamples"] - i)
            starts = rng.integers(0, n, (size, math.ceil(n / block)))
            ix = (starts[:, :, None] + np.arange(block)).reshape(size, -1)[:, :n] % n
            sample = rates[ix]
            sr = sample.mean(axis=1) / sample.std(axis=1, ddof=1) * math.sqrt(252)
            diffs.extend(sr[:, 1] - sr[:, 0])
        lo, hi = np.quantile(diffs, [0.025, 0.975])
        yield dict(block=block, low=lo, high=hi)


def review(run):
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    design = json.loads((run / "design.json").read_bytes())
    assert run.resolve().parent == ROOT.resolve() and run.name.isdigit()
    assert digest(REF / "selections.csv") == design["selection_sha256"]
    cases = design["cases"]
    assert list(cases) == [f"T{i}" for i in range(9)]
    selections = rows(REF / "selections.csv")
    weeks = [s["effective"] for s in selections]
    pools = [set(s["symbols"].split(",")) for s in selections]

    def eligible(day):
        return pools[bisect_right(weeks, day) - 1]

    dates = [r["time"][:10] for r in rows(REF / "equity_curve.csv")]
    assert dates == sorted(set(dates)) and len(dates) == 2417
    split = bisect_left(dates, "2022")
    assert (dates[split - 1], dates[split], len(dates) - split) == (
        "2021-12-31",
        "2022-01-04",
        1200,
    )
    periods = {"all": (0, len(dates)), "post": (split, len(dates)), "pre": (0, split)}
    for year in range(2017, 2027):
        periods[str(year)] = (
            bisect_left(dates, str(year)),
            bisect_left(dates, str(year + 1)),
        )
    output = []
    matrix = []
    signal_check = {}
    for key, (buy, sell) in cases.items():
        folder = run / "accounts" / key
        curve = rows(folder / "equity_curve.csv")
        assert [r["time"][:10] for r in curve] == dates
        nav = np.array([START] + [float(r["equity"]) for r in curve])
        assert np.all(np.isfinite(nav)) and nav.min() > 0
        matrix.append(nav)
        for r in curve:
            same(
                sum(float(r[k]) for k in ("cash", "market_value", "receivable")),
                float(r["equity"]),
            )
        orders, signal_check[key] = check_trades(
            folder, set(dates), eligible, buy, sell
        )
        summary = json.loads((folder / "summary.json").read_bytes())
        for tag, (i, j) in periods.items():
            stat = metrics(nav[i : j + 1], dates[i:j])
            if tag == "all":
                same(stat["annual"] * 100, summary["annualized_pct"])
                same(stat["drawdown"] * 100, summary["max_drawdown_pct"])
                same(stat["sharpe"], summary["sharpe"])
            output.append(
                dict(
                    case=key,
                    period=tag,
                    start=dates[i],
                    end=dates[j - 1],
                    **stat,
                    **activity(orders, curve[i:j], dates[i], dates[j - 1]),
                )
            )
    matrix = np.array(matrix).T
    returns = np.diff(matrix, axis=0) / matrix[:-1]
    daily = [
        dict(day=d, **dict(zip(cases, v, strict=True)))
        for d, v in zip(dates, matrix[1:], strict=True)
    ]
    rolling = []
    bootstrap = []
    for tag in ["all", "post", "pre"]:
        i, j = periods[tag]
        for k in range(i + 756, j + 1):
            if k != j and dates[k - 1][:7] == dates[k][:7]:
                continue
            window = returns[k - 756 : k]
            sr = window.mean(axis=0) / window.std(axis=0, ddof=1) * math.sqrt(252)
            rolling.append(
                dict(
                    period=tag,
                    start=dates[k - 756],
                    end=dates[k - 1],
                    **dict(zip(cases, sr, strict=True)),
                )
            )
        if tag != "pre":
            for b in paired_bootstrap(returns[i:j, [0, 2]], design["bootstrap"]):
                bootstrap.append(dict(period=tag, **b))
    for r in output:
        if r["period"] in ("all", "post"):
            print(
                r["case"],
                r["period"],
                *(f"{r[f]:.6f}" for f in ("annual", "sharpe", "drawdown", "usage")),
                r["buys"],
                r["peak"],
                r["trough"],
            )
    print(bootstrap)
    stats = run / "metrics"
    stats.mkdir()
    for filename, records in [
        ("periods", output),
        ("daily", daily),
        ("rolling", rolling),
        ("paired", bootstrap),
    ]:
        save(stats / (filename + ".csv"), records)
    (stats / "audit.json").write_text(json.dumps(signal_check, indent=2))
    (run / "source/validation").mkdir()
    shutil.copyfile(__file__, run / "source/validation/round1.py")


if __name__ == "__main__":
    review(Path(sys.argv[1]))
