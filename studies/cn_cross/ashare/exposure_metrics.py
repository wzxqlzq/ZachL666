"""Closing exposure and relative performance on the 2017–2026 CN study calendar.

The supplied benchmark contains one close-to-close simple return per session,
including the first session. The benchmark identity belongs to the caller.
Zero risk-free rate, 252 trading days, and annualized arithmetic active return.
Capture ratios use geometric mean monthly returns for the same up/down months.
"""

from math import fsum, isclose, isfinite, sqrt

import numpy as np


def _capture(portfolio, market, days):
    # This study starts at a month boundary. Its last month ends on Dec 16.
    starts = [0]
    for i in range(1, len(days)):
        if days[i][:7] != days[i - 1][:7]:
            starts.append(i)
    n = len(starts) - int(days[-1][:7] == "2026-12")
    p, m = (
        np.add.reduceat(np.log1p(series), starts)[:n] for series in (portfolio, market)
    )
    out = {}
    for name, mask in (("up", m > 1e-14), ("down", m < -1e-14)):
        out[name + "_months"] = int(mask.sum())
        out[name + "_capture"] = (
            float(np.expm1(p[mask].mean()) / np.expm1(m[mask].mean()))
            if mask.any()
            else None
        )
    return out


def relative(returns, benchmark, days):
    """Geometric benchmark CAGR plus arithmetic relative statistics, as fractions."""
    p, m = (np.asarray(values, dtype=float) for values in (returns, benchmark))
    if len(days) < 2 or list(days) != sorted(set(days)):
        raise ValueError("Expected distinct ascending CN trading dates")
    for series in p, m:
        if (
            series.shape != (len(days),)
            or not np.isfinite(series).all()
            or (series <= -1).any()
        ):
            raise ValueError("Missing, misaligned or invalid daily returns")
    active = p - m
    te = float(active.std(ddof=1) * sqrt(252))
    active_return = float(active.mean() * 252)
    x, y = m - m.mean(), p - p.mean()
    xx, yy, xy = float(x @ x), float(y @ y), float(x @ y)
    beta = xy / xx if np.ptp(m) > 0 else None
    corr = xy / sqrt(xx * yy) if beta is not None and np.ptp(p) > 0 else None
    return {
        "benchmark_cagr": float(np.expm1(np.log1p(m).mean() * 252)),
        "active_return": active_return,
        "tracking_error": te,
        "ir": active_return / te if te > 1e-14 else None,
        "correlation": corr,
        "beta": beta,
        "alpha": float((p.mean() - beta * m.mean()) * 252)
        if beta is not None
        else None,
        "treynor": float(p.mean() * 252 / beta)
        if beta is not None and abs(beta) > 1e-14
        else None,
        **_capture(p, m, days),
    }


def _exposure(b, levels):
    """Rebuild closing marks, adjusting stale prices only on known ex-dates."""
    marks = {}
    gross, counts, effective, top_one, top_three = [], [], [], [], []
    previous = {}
    for row, prev, nav in zip(b.daily, levels[:-1], levels[1:], strict=True):
        day = row["day"]
        previous[day] = prev
        i = b.v.ix[day]
        positions = row["holdings"]
        prices = {}
        for symbol, qty in positions.items():
            bar = b.v.px[symbol][i]
            if bar[4] > 0:
                mark = float(bar[3])
            else:
                mark = marks[symbol]
                event = b.v.events.get(symbol, {}).get(i)
                if event:
                    mark = round(mark * float(event["multiplier"]), 10)
            if qty <= 0 or not isfinite(mark) or mark <= 0:
                raise ValueError((day, symbol, "invalid closing holding"))
            prices[symbol] = mark
        marks = prices
        values = sorted((marks[s] * q for s, q in positions.items()), reverse=True)
        total = fsum(values)
        if not isclose(total, row["mv"], abs_tol=1e-5, rel_tol=1e-13):
            raise ValueError((day, "closing exposure disagrees with account"))
        gross.append(total / nav)
        counts.append(len(values))
        top_one.append(values[0] / nav if values else 0)
        top_three.append(fsum(values[:3]) / nav)
        if total:
            effective.append(total**2 / fsum(value**2 for value in values))

    # Both sides count actual fills, not submitted sizes or terminal conversions.
    both = fsum(order["amount"] / previous[order["day"]] for order in b.orders)
    both *= 252 / len(b.daily)
    return {
        "turnover": both / 2,
        "turnover_both": both,
        "mean_exposure": fsum(gross) / len(gross),
        "max_exposure": float(max(gross)),
        "mean_count": fsum(counts) / len(counts),
        "mean_effective": fsum(effective) / len(effective) if effective else None,
        "invested_share": len(effective) / len(gross),
        "mean_top1": fsum(top_one) / len(top_one),
        "max_top1": float(max(top_one)),
        "mean_top3": fsum(top_three) / len(top_three),
    }


def summarize(b, benchmark, days):
    """Return benchmark and exposure metrics for one complete paired replay."""
    if list(days) != [row["day"] for row in b.daily]:
        raise ValueError("Benchmark and account dates differ")
    levels = np.asarray([b.p["initial"], *(row["nav"] for row in b.daily)], float)
    if not np.isfinite(levels).all() or (levels <= 0).any():
        raise ValueError("Expected positive finite account levels")
    returns = np.diff(levels) / levels[:-1]
    return {**relative(returns, benchmark, days), **_exposure(b, levels)}
