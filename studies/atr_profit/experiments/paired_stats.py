"""Paired Sharpe differences for all pre-specified main A-share accounts.

All contrasts use the same sequence of circular return blocks. Intervals
condition on the selected strategies and the observed history. They do not
account for earlier model selection.
"""

from bisect import bisect_left
from datetime import date

import numpy as np

BLOCK = 60
REPS = 5000
SEED = 20261222
VARIANTS = ("plain", "raw", "lock", "both", "layer")
CONTRASTS = (
    ("both", "plain"),
    ("both", "lock"),
    ("raw", "plain"),
    ("layer", "plain"),
    ("lock", "plain"),
)


def _sharpe(returns):
    sd = returns.std(axis=0, ddof=1)
    if not np.all(sd > 0):
        raise ValueError("Undefined Sharpe for a constant or invalid return series")
    return np.sqrt(252) * returns.mean(axis=0) / sd


def _bootstrap_sharpes(returns, reps=REPS, block=BLOCK, seed=SEED):
    """Sum precomputed first and second moments over blocks in small batches."""
    n, k = returns.shape
    rng = np.random.default_rng(seed)
    starts = rng.integers(n, size=(reps, (n + block - 1) // block))
    # Center before forming second moments to reduce cancellation. Only the
    # last block may be shorter than the declared circular block length.
    center = returns.mean(axis=0)
    wrapped = returns[np.arange(n + block - 1) % n] - center
    moments = np.column_stack((wrapped, wrapped**2))
    prefix = np.vstack((np.zeros(2 * k), moments.cumsum(axis=0)))
    full = prefix[block:] - prefix[:n]
    tail = (n - 1) % block + 1
    last = prefix[tail : n + tail] - prefix[:n]
    scores = np.empty((reps, k))
    for i in range(0, reps, 200):
        ix = starts[i : i + 200]
        sums = full[ix[:, :-1]].sum(axis=1) + last[ix[:, -1]]
        s, ss = sums[:, :k], sums[:, k:]
        variance = (ss - s**2 / n) / (n - 1)
        if not np.all(variance > 0):
            raise ValueError("Undefined Sharpe in a bootstrap replicate")
        scores[i : i + len(ix)] = np.sqrt(252) * (center + s / n) / np.sqrt(variance)
    return scores


def analyze(curves, days):
    """Return differences (lhs minus rhs) and paired intervals, annualized at 252."""
    days = list(days)
    if (
        days != sorted(set(days))
        or any(date.fromisoformat(d).isoformat() != d for d in days)
        or not days
        or days[0] < "2017-01-01"
    ):
        raise ValueError("Expected unique chronological ISO dates starting in 2017")
    cut = bisect_left(days, "2022-01-01")
    if min(cut, len(days) - cut) < 2:
        raise ValueError("Both subperiods require at least two returns")

    groups = [(initial, mode) for initial in (1, 2) for mode in ("auction", "guard02")]
    keys = [("main", initial, v, m) for initial, m in groups for v in VARIANTS]
    if {k for k in curves if k[0] == "main"} != set(keys):
        raise ValueError("Expected the 20 pre-specified main accounts")
    nav = np.column_stack([curves[k] for k in keys]).astype(float, copy=False)
    if (
        nav.shape != (len(days) + 1, len(keys))
        or not np.isfinite(nav).all()
        or not (nav > 0).all()
    ):
        raise ValueError("Need positive finite account values including initial NAV")
    returns = np.diff(nav, axis=0) / nav[:-1]
    pairs = [(i, m, a, b) for i, m in groups for a, b in CONTRASTS]
    index = {k: j for j, k in enumerate(keys)}
    left = [index["main", i, a, m] for i, m, a, _ in pairs]
    right = [index["main", i, b, m] for i, m, _, b in pairs]

    def difference(x):
        return x[..., left] - x[..., right]

    point = difference(_sharpe(returns))
    early = difference(_sharpe(returns[:cut]))
    late = difference(_sharpe(returns[cut:]))
    cagr = difference(np.expm1(np.log(nav[-1] / nav[0]) * 252 / len(days)))
    boot = difference(_bootstrap_sharpes(returns))
    low, high = np.quantile(boot, [0.025, 0.975], axis=0)
    se = boot.std(axis=0, ddof=1)
    # Identical accounts have exactly zero difference and need no adjustment.
    standardized = np.zeros_like(boot)
    np.divide(np.abs(boot - point), se, out=standardized, where=se > 0)
    critical = float(np.quantile(standardized.max(axis=1), 0.95))
    return [
        dict(
            init=i,
            mode=m,
            lhs=a,
            rhs=b,
            contrast=f"{a}-{b}",
            d_sharpe=float(point[j]),
            d_cagr=float(cagr[j]),
            d_early=float(early[j]),
            d_late=float(late[j]),
            lo=float(low[j]),
            hi=float(high[j]),
            sim_lo=float(point[j] - critical * se[j]),
            sim_hi=float(point[j] + critical * se[j]),
            se=float(se[j]),
            critical=critical,
            block=BLOCK,
            reps=REPS,
            seed=SEED,
        )
        for j, (i, m, a, b) in enumerate(pairs)
    ]
