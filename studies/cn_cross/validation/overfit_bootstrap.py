"""Paired block bootstrap. Approximate search correction over recorded fixed paths."""

import numpy as np
from studies.cn_cross.validation.metrics import sharpe, DRAWS, SEED
from studies.cn_cross.experiments.drawdown import write


def simulate(paths, block, selected):
    """Synchronous circular blocks. Store only sufficient statistics and selected draws."""
    n = len(next(iter(paths.values())))
    m = (n + block - 1) // block
    rng = np.random.default_rng([SEED, n, block])
    starts = rng.integers(n, size=(DRAWS, m))
    lengths = np.full(m, block)
    lengths[-1] = n - (m - 1) * block
    ends = starts + lengths
    idx = (starts[0, :, None] + np.arange(block)) % n
    idx = idx.ravel()[:n]
    samples = []
    cashmax = np.full(DRAWS, -np.inf)
    for x in paths.values():
        ext = np.r_[x, x[:block]]
        cs = np.r_[0.0, ext.cumsum()]
        sq = np.r_[0.0, (ext * ext).cumsum()]
        mean = (cs[ends] - cs[starts]).sum(axis=1) / n
        std = np.sqrt(((sq[ends] - sq[starts]).sum(axis=1) - n * mean**2) / (n - 1))
        s = mean / std * np.sqrt(252.0)
        assert abs(s[0] - sharpe(x[idx])) < 1e-9
        samples.append(s)
        cashmax = np.maximum(cashmax, (mean - x.mean()) / std * np.sqrt(252))
    # Compare max daily-close drawdowns on equally long account-return histories.
    dd = {}
    for key in selected:
        logs = np.log1p(paths[key])
        draws = []
        for j in range(0, DRAWS, 100):
            ix = ((starts[j : j + 100, :, None] + np.arange(block)) % n).reshape(
                -1, m * block
            )[:, :n]
            level = np.cumsum(logs[ix], axis=1)
            high = np.maximum(0.0, np.maximum.accumulate(level, axis=1))
            draws.extend(np.expm1((level - high).min(axis=1)))
        dd[key] = np.array(draws)
    return np.array(samples), cashmax, dd


def tail(stat, h):
    return (1 + int(np.sum(stat >= h))) / (1 + len(stat))


def bootstrap(root, paths, narrow, keys):
    items = list(paths)
    assert list(narrow) == items[: len(narrow)]
    actual = np.array([sharpe(paths[k]) for k in items])
    focus = items.index(keys[0])
    records = []
    risk = []
    extremes = []
    for block in (60, 20, 120):
        sims, zero, dd = simulate(paths, block, keys)
        for k in keys:
            j = items.index(k)
            lo, hi = np.quantile(sims[j], [0.025, 0.975])
            risk.append(
                dict(
                    strategy=k,
                    block=block,
                    draws=DRAWS,
                    sharpe=actual[j],
                    low=lo,
                    high=hi,
                    breach=np.mean(dd[k] < -0.30),
                    dd50=np.median(dd[k]),
                    dd05=np.quantile(dd[k], 0.05),
                    dd95=np.quantile(dd[k], 0.95),
                )
            )
        for family, size in [("current", len(narrow)), ("extended", len(paths))]:
            scores = actual[:size]
            dist = sims[:size]
            best = scores.argmax()
            assert abs(scores[best] - actual[focus]) < 1e-10
            residual = dist - scores[:, None]
            top = np.argmax(dist, axis=0)
            extremes.append(
                dict(
                    family=family,
                    paths=size,
                    block=block,
                    maximum=scores[best],
                    p_zero=tail(zero, scores[best]) if family == "extended" else "NA",
                    focus_wins=float(np.mean(top == focus)),
                    mean_noise=np.mean(residual.max(axis=0)),
                    top_decile=np.mean((dist > dist[focus]).sum(axis=0) < size * 0.1),
                )
            )
            for ref in keys[1:]:
                j = items.index(ref)
                delta = scores[focus] - scores[j]
                paired = dist[focus] - dist[j]
                low, high = np.quantile(paired, [0.025, 0.975])
                maxnull = residual.max(axis=0) - residual[j]
                crit = np.quantile(maxnull, 0.95)
                records.append(
                    dict(
                        family=family,
                        paths=size,
                        block=block,
                        reference=ref,
                        delta=delta,
                        low=low,
                        high=high,
                        p_single=tail(paired - delta, delta),
                        p_search=tail(maxnull, delta),
                        cutoff=crit,
                        lower_bound=delta - crit,
                    )
                )
        print("bootstrap", block, len(paths), flush=True)
    write(root / "search.csv", records)
    write(root / "risk.csv", risk)
    write(root / "maxima.csv", extremes)
