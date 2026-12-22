"""Calendar-aligned diagnostics for the two A-share execution policies."""

import csv
from bisect import bisect_left, bisect_right
from pathlib import Path

import numpy as np

from .cn_analysis import MODES, metrics, resample
from .common import load, read, write

WINDOW = 3 * 252
LIMIT = np.nextafter(0.30, 1.0)  # 1 - 0.7 rounds one ulp above 0.30.
MEASURES = ("total", "cagr", "sharpe", "mdd", "vol")


def _stats(levels):
    """A single day or zero volatility has no defined sample Sharpe."""
    if len(levels) == 2:
        r = levels[1] / levels[0] - 1
        return dict(
            total=r,
            cagr=(1 + r) ** 252 - 1,
            sharpe=None,
            mdd=max(0, -r),
            vol=None,
            peak=0,
            valley=int(r < 0),
        )
    with np.errstate(divide="ignore", invalid="ignore"):
        m = metrics(levels)
    if not np.isfinite(m["sharpe"]) or m["vol"] < 1e-14:
        m["sharpe"] = None
    return m


def _period(levels, dates, first, stop):
    # Return indices are [first, stop). The opening NAV belongs to the prior close.
    m = _stats(levels[first : stop + 1])
    return dict(
        begin=dates[first + 1],
        end=dates[stop],
        days=stop - first,
        **{k: m[k] for k in MEASURES},
        peakday=dates[first + m["peak"]],
        lowday=dates[first + m["valley"]],
    )


def _windows(levels, dates):
    """Month-end or final available close, with exactly 756 daily returns."""
    n = len(levels) - 1
    return [
        _period(levels, dates, i - WINDOW, i)
        for i in range(WINDOW, n + 1)
        if i == n or dates[i][:7] != dates[i + 1][:7]
    ]


def _omissions(levels, dates):
    """Delete one year's returns and compound the rest without resetting positions."""
    years = np.array([d[:4] for d in dates[1:]])
    gross = levels[1:] / levels[:-1]
    rows = []
    for year in np.unique(years):
        kept = gross[years != year]
        if len(kept):
            m = _stats(np.r_[1.0, kept.cumprod()])
            rows.append(dict(year=year, days=len(kept), **{k: m[k] for k in MEASURES}))
    return rows


def _robust(windows, dropped):
    def least(rows):
        return min((r["sharpe"] for r in rows if r["sharpe"] is not None), default=None)

    return dict(
        windows=len(windows),
        roll_pass=np.mean([r["mdd"] <= LIMIT for r in windows]) if windows else None,
        roll_min_sharpe=least(windows),
        roll_max_mdd=max((r["mdd"] for r in windows), default=None),
        drop_min_sharpe=least(dropped),
        drop_max_mdd=max((r["mdd"] for r in dropped), default=None),
    )


def _paired(a, b):
    """Use the study's seeded, paired circular draws. Keep memory bounded per pair."""
    left, right = _stats(a), _stats(b)
    with np.errstate(invalid="ignore", divide="ignore"):
        s, annual = resample(np.column_stack((a, b)), 60, nrep=5000)
    row = {}
    for key, sample in (("sharpe", s), ("cagr", annual)):
        delta = lo = hi = None
        if left[key] is not None and right[key] is not None:
            delta = left[key] - right[key]
            valid = np.isfinite(sample).all(axis=1)
            if valid.any():
                diff = sample[valid, 0] - sample[valid, 1]
                lo, hi = np.quantile(diff, [0.025, 0.975])
        row.update({key: delta, key + "_lo": lo, key + "_hi": hi})
    return row


def evaluate(src, out, start="2019-01-07", control="CSI", end=None):
    """Read a caller-verified ledger and write separate rows for each execution.

    Dates are inclusive. A clipped range carries the prior close into its first day.
    """
    src, out = Path(src), Path(out)
    days = load(src / "meta.json")["days"]
    if days != sorted(set(days)):
        raise ValueError("Ledger sessions must be unique and sorted")
    lo = bisect_left(days, start)
    hi = len(days) if end is None else bisect_right(days, end)
    if hi - lo < 2:
        raise ValueError("Evaluation needs at least two sessions")
    dates = [days[lo - 1] if lo else "initial", *days[lo:hi]]
    n = hi - lo
    spans = {"full": (0, n)}
    for name, first, after in (
        ("early", "2019", "2022"),
        ("late", "2022", None),
        ("recent", "2025", None),
    ):
        spans[name] = (
            bisect_left(days, first, lo, hi) - lo,
            bisect_left(days, after, lo, hi) - lo if after else n,
        )
    for year in sorted({d[:4] for d in dates[1:]}):
        spans[year] = (
            bisect_left(days, year, lo, hi) - lo,
            bisect_right(days, year + "-12-31", lo, hi) - lo,
        )

    rows = read(src / "accounts.csv")
    keys = [(r["scenario"], r["arm"], r["case"]) for r in rows]
    expected = {(t, a, m) for t, a, _ in keys for m in MODES}
    if (
        len(keys) != len(expected)
        or set(keys) != expected
        or ("base", control, MODES[0]) not in expected
    ):
        raise ValueError("Expected both executions for every account and its control")
    curves = {}
    with np.load(src / "nav.npz") as z:
        if set(z.files) != {"__".join(k) for k in keys}:
            raise ValueError("Mismatched ledger manifest and NAV keys")
        for k in keys:
            v = z["__".join(k)]
            if v.shape != (len(days) + 1,) or not np.all(np.isfinite(v) & (v > 0)):
                raise ValueError(f"Invalid NAV for {k}")
            curves[k] = v[lo : hi + 1]

    tables = dict(periods=[], robust=[], rolling=[], drop=[], paired=[])
    max_dd = {}
    for (scenario, arm, case), v in curves.items():
        tag = dict(arm=arm, case=case)
        for period, (i, j) in spans.items():
            if i >= j:
                continue
            p = _period(v, dates, i, j)
            key = (scenario, arm, period)
            max_dd[key] = max(max_dd.get(key, 0), p["mdd"])
            tables["periods"].append(dict(**tag, scenario=scenario, period=period, **p))
        if scenario != "base":
            continue
        windows, dropped = _windows(v, dates), _omissions(v, dates)
        tables["rolling"].extend(dict(**tag, **x) for x in windows)
        tables["drop"].extend(dict(**tag, **x) for x in dropped)
        tables["robust"].append(dict(**tag, **_robust(windows, dropped)))
        paired = _paired(v, curves["base", control, case])
        tables["paired"].append(dict(**tag, control=control, **paired))
    for x in tables["periods"]:
        x["passpair"] = int(max_dd[x["scenario"], x["arm"], x["period"]] <= LIMIT)

    out.mkdir(parents=True, exist_ok=True)
    for name, records in tables.items():
        path = out / f"universe_{name}.csv"
        if records:
            write(path, records)
        else:
            # Short date ranges may contain no full rolling window or no retained year.
            cols = (
                ["year", "days", *MEASURES]
                if name == "drop"
                else ["begin", "end", "days", *MEASURES, "peakday", "lowday"]
            )
            with path.open("x", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerow(["arm", "case", *cols])
    return tables
