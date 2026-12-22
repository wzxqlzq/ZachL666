"""Market-independent cap80 rule from the frozen CSI300 correlation study.

The caller handles dated membership, prices, corporate actions, and calendars.
All rows must be in ascending security ID order for deterministic tie-breaking.
"""

import numpy as np


def features(high, low, close):
    """Score the last 100 valid bars in chronological order, adjusted as of cutoff."""
    hi, lo, c = (np.asarray(a, dtype=float) for a in (high, low, close))
    if c.ndim != 2 or c.shape[1] != 100 or hi.shape != c.shape or lo.shape != c.shape:
        raise ValueError("Expected three aligned N by 100 price arrays")
    if any(not np.isfinite(a).all() or (a <= 0).any() for a in (hi, lo, c)):
        raise ValueError("Bar windows require positive finite prices")

    prev = c[:, -41:-1]
    tr = np.maximum(hi[:, -40:], prev) - np.minimum(lo[:, -40:], prev)
    p = c[:, -60:]
    dd = 1 - p / np.maximum.accumulate(p, axis=1)
    return np.stack(
        (
            tr.mean(axis=1) / c[:, -1],
            -c[:, -1] / hi.max(axis=1),
            np.sqrt((dd**2).mean(axis=1)),
        ),
        axis=1,
    )


def _correlations(r):
    """Signed Pearson on overlapping sessions. Unusable pairs receive 1."""
    valid = np.isfinite(r).astype(float)
    x = np.where(np.isfinite(r), r, 0.0)
    counts = valid @ valid.T
    sums = x @ valid.T
    squares = (x * x) @ valid.T
    cov = counts * (x @ x.T) - sums * sums.T
    var = np.maximum(0, counts * squares - sums * sums)
    den = np.sqrt(var * var.T)
    corr = np.ones_like(cov)
    np.divide(cov, den, out=corr, where=(counts >= 48) & (den > 1e-14))
    return np.clip(corr, -1, 1)


def choose(scores, returns, *, omit_atr=False):
    """Pick 10 from the top 30, using the previous 60 aligned daily returns.

    Returns selected row IDs, all ranked row IDs, one-based weighted points in
    input row order, and the count of times the correlation cap was relaxed.
    """
    sc = np.asarray(scores, dtype=float)
    r = np.asarray(returns, dtype=float)
    if sc.ndim != 2 or sc.shape[1] != 3 or sc.shape[0] < 10:
        raise ValueError("Need at least 10 rows and exactly three features")
    if r.shape != (len(sc), 60):
        raise ValueError("Expected 60 aligned return sessions for each score row")
    if not np.isfinite(sc).all() or np.isinf(r).any():
        raise ValueError("Scores must be finite, use NaN for missing returns")

    ranks = np.argsort(np.argsort(sc, axis=0, kind="stable"), axis=0)
    points = (ranks + 1) @ np.array([0 if omit_atr else 10, 4, 4])
    return select_points(points, r)


def select_points(points, r):
    """Apply the fixed shortlist and correlation rule to precomputed scores."""
    order = np.argsort(points, kind="stable")
    shortlist = order[:30]
    corr = _correlations(r[shortlist])
    remaining = np.ones(len(shortlist), dtype=bool)
    worst = np.full(len(shortlist), -1.0)
    selected = []
    fallback = 0
    for _ in range(10):
        eligible = np.flatnonzero(remaining & (worst <= 0.8))
        if len(eligible):
            winner = eligible[0]
        else:
            fallback += 1
            winner = np.argmin(np.where(remaining, worst, np.inf))
        selected.append(winner)
        remaining[winner] = False
        worst = np.maximum(worst, corr[:, winner])
    return shortlist[selected], order, points, fallback
