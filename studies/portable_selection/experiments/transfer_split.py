"""Cross pool and cross time. Split periods never reset existing accounts here."""

from itertools import combinations
import numpy as np
from .transfer_stats import classes, POOLS, MODES, value, LIMIT


def aggregate(daily, subset):
    """Exact concatenation from precomputed within-year return and drawdown statistics."""
    use = [daily[y] for y in subset]
    n = sum(x[0] for x in use)
    s = sum(x[1] for x in use)
    dev = np.sqrt(np.maximum(0, (sum(x[2] for x in use) - s * s / n) / (n - 1)))
    sharp = np.sqrt(252) * s / n / dev
    level, peak, worst = 1.0, 1.0, 0.0
    for _, _, _, gross, top, bottom, dd in use:
        worst = np.maximum(np.maximum(worst, dd), 1 - (level * bottom) / peak)
        peak = np.maximum(peak, level * top)
        level = level * gross
    return sharp.min(axis=-1), worst.max(axis=-1)


def prepare(v, days):
    ret = v[1:] / v[:-1] - 1
    years = np.asarray([int(d[:4]) for d in days])
    table = {}
    for y in sorted(set(years)):
        x = ret[years == y]
        z = np.concatenate([np.ones_like(x[:1]), np.cumprod(1 + x, axis=0)])
        dd = (1 - z / np.maximum.accumulate(z, axis=0)).max(0)
        table[y] = len(x), x.sum(0), (x * x).sum(0), z[-1], z.max(0), z.min(0), dd
    return table


def splits(grid, days):
    keys = sorted(grid)
    rep = classes(grid)
    unique = [i for i, k in enumerate(keys) if rep[k] == k]
    nav = np.stack([grid[k][a, m] for a in POOLS for k in keys for m in MODES], 1)
    nav = nav.reshape(len(days) + 1, 2, len(keys), 2)
    by_year = prepare(nav, days)
    years = tuple(by_year)
    rows = []
    rejected = []
    for yrs in [years, years[:8]]:
        chunks = list(combinations(yrs, len(yrs) // 2))
        scores = {part: aggregate(by_year, part) for part in chunks}
        for part in (chunks[0], chunks[len(chunks) // 2], chunks[-1]):
            z = nav[1:] / nav[:-1] - 1
            mask = np.array([int(d[:4]) in part for d in days])
            levels = np.concatenate([np.ones_like(z[:1]), (1 + z[mask]).cumprod(0)])
            for i in range(2):
                for j in [0, len(keys) // 2, len(keys) - 1]:
                    vals = [value(levels[:, i, j, t]) for t in range(2)]
                    np.testing.assert_allclose(
                        [min(q["sharpe"] for q in vals), max(q["mdd"] for q in vals)],
                        [arr[i, j] for arr in scores[part]],
                        atol=1e-11,
                        rtol=0,
                    )
        for part, (s, dd) in scores.items():
            other = tuple(y for y in yrs if y not in part)
            for i, a in enumerate(POOLS):
                ok = dd[i] <= LIMIT
                index = int(np.argmax(np.where(ok, np.round(s[i], 12), -np.inf)))
                info = dict(
                    years=len(yrs),
                    train=",".join(map(str, part)),
                    test=",".join(map(str, other)),
                    origin=a,
                )
                if not ok.any():
                    rejected.append(info)
                    continue
                for scenario, tgt, j in [
                    ("change_pool", part, 1 - i),
                    ("change_time", other, i),
                    ("both", other, 1 - i),
                ]:
                    u, r = scores[tgt]
                    ref = u[j, unique]
                    m = float(np.median(ref))
                    val = float(u[j, index])
                    rows.append(
                        dict(
                            **info,
                            selected=keys[index],
                            train_score=s[i, index],
                            scenario=scenario,
                            pool=POOLS[j],
                            result=val,
                            median=m,
                            excess=val - m,
                            low=int(val <= m + 1e-12),
                            raw_low=int(val <= np.median(u[j]) + 1e-12),
                            dd=r[j, index],
                            failed=int(r[j, index] > LIMIT),
                        )
                    )
    summary = []
    for n in [len(years), 8]:
        for a in POOLS:
            for t in ("change_pool", "change_time", "both"):
                g = [
                    r
                    for r in rows
                    if r["origin"] == a and r["years"] == n and r["scenario"] == t
                ]
                summary.append(
                    dict(
                        years=n,
                        origin=a,
                        scenario=t,
                        n=len(g),
                        skipped=sum(
                            x["origin"] == a and x["years"] == n for x in rejected
                        ),
                        low=sum(q["low"] for q in g),
                        low_rate=np.mean([q["low"] for q in g]),
                        raw_rate=np.mean([q["raw_low"] for q in g]),
                        median=np.median([q["excess"] for q in g]),
                        mean=np.mean([q["excess"] for q in g]),
                        failed=sum(q["failed"] for q in g),
                    )
                )
    return rows, summary, rejected
