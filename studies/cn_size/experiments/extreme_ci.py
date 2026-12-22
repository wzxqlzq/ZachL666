"""Circular moving-block bootstrap, drawing the same days for all three accounts."""

from math import ceil, sqrt
from statistics import mean, stdev

import numpy as np
from common import args, close, dump, read, save

SEED = 20261219
N = 10000
L = 20
TAGS = ["base", "cap50", "cap20"]
STATS = ["annual", "sharpe", "dd", "cumulative"]


def evaluate(x):
    # samples, accounts, consecutive daily returns
    n = x.shape[-1]
    v = np.cumprod(x + 1, axis=-1)
    highs = np.maximum(1, np.maximum.accumulate(v, axis=-1))
    dd = (v / highs).min(axis=-1) - 1
    return np.stack(
        [
            (v[:, :, -1] ** (252 / n) - 1) * 100,
            x.mean(axis=-1) / x.std(axis=-1, ddof=1) * sqrt(252),
            dd * 100,
            (v[:, :, -1] - 1) * 100,
        ],
        axis=-1,
    )


def independent(z):
    prices = [1.0]
    for x in z:
        prices.append(prices[-1] * (1 + x))
    top = 1.0
    dd = 0.0
    for v in prices:
        top = max(v, top)
        dd = min(dd, v / top - 1)
    return [
        (prices[-1] ** (252 / len(z)) - 1) * 100,
        mean(z) * sqrt(252) / stdev(z),
        dd * 100,
        (prices[-1] - 1) * 100,
    ]


def main():
    a = args()
    d = a.run
    cols = []
    days = []
    for tag in TAGS:
        b = read(d / "accounts" / tag / "equity_curve.csv")
        ds = [r["time"][:10] for r in b]
        if days:
            assert ds == days
        else:
            days = ds
        p = np.array([1e7] + [float(r["equity"]) for r in b])
        cols.append(np.diff(p) / p[:-1])
    results = []
    tests = 0
    for period, start in [
        ("full", 0),
        ("2022+", next(i for i, day in enumerate(days) if day >= "2022")),
    ]:
        ret = np.array(cols)[:, start:]
        n = ret.shape[1]
        pts = evaluate(ret[None, :, :])[0]
        samples = np.empty((N, 3, 4))
        rng = np.random.default_rng(SEED)
        for k in range(0, N, 32):
            size = min(32, N - k)
            starts = rng.integers(n, size=(size, ceil(n / L)))
            loc = ((starts[:, :, None] + np.arange(L)) % n).reshape(size, -1)[:, :n]
            x = np.ascontiguousarray(ret[:, loc].transpose(1, 0, 2))
            estimates = evaluate(x)
            if k in [0, 3200, 6400, 9984]:
                for i in range(3):
                    z = [
                        float(ret[i, (int(o) + day) % n])
                        for o in starts[0]
                        for day in range(L)
                    ][:n]
                    for val, ref in zip(estimates[0, i], independent(z), strict=True):
                        close(val, ref)
                    tests += 1
            samples[k : k + size] = estimates
        for i, tag in enumerate(TAGS):
            for metric, key in enumerate(STATS):
                for op in ["level", "vs_base"] if i else ["level"]:
                    point = pts[i, metric]
                    values = samples[:, i, metric]
                    if op == "vs_base":
                        point -= pts[0, metric]
                        values = values - samples[:, 0, metric]
                    lo, hi = np.percentile(values, [2.5, 97.5])
                    for quantile, v in ((0.025, lo), (0.975, hi)):
                        t = quantile * (N - 1)
                        j = int(t)
                        srt = sorted(values)
                        close(v, srt[j] + (t - j) * (srt[j + 1] - srt[j]))
                    results.append(
                        dict(
                            period=period,
                            account=tag,
                            comparison=op,
                            metric=key,
                            estimate=point,
                            lo95=lo,
                            hi95=hi,
                        )
                    )
                    if tag == "cap50" and op == "vs_base":
                        print(period, key, *[round(t, 5) for t in [point, lo, hi]])
    save(d / "confidence.csv", results)
    dump(
        d / "bootstrap.json",
        dict(
            seed_per_period=SEED,
            method="paired circular 20-day moving blocks, 2.5% / 97.5% quantiles",
            reps=N,
            block=L,
            numpy=np.__version__,
            batch_size=32,
            scalar_check_paths=tests,
        ),
    )


if __name__ == "__main__":
    main()
