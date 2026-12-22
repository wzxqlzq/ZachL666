"""Paired moving block resampling and rolling tests. No optimization."""

import numpy as np
from settings import OUT, SRC, specs, read, write

labels = list(specs)
assert labels[-1] == "TW8"
trades = read(OUT / "annotated.csv")
points = read(OUT / "summary.csv")
allbooks = read(OUT / "books.csv")
days = [q["day"] for q in read(SRC / "market.csv")]
daily = {}
for k in specs:
    nav = np.array(
        [1e7]
        + [float(r["equity"]) for r in read(OUT / "finite" / k / "equity_curve.csv")]
    )
    daily[k] = np.diff(nav) / nav[:-1]
year = np.array([int(d[:4]) for d in days])
periods = {"2022+": year >= 2022, "full": year > 0}
intervals, annual, gates, beats, rolling = [], [], [], [], []
niter = 10000


def point(k, f, p):
    return next(q for q in points if (q["key"], q["fund"], q["period"]) == (k, f, p))


def sr(x):
    return np.sqrt(252) * x.mean(axis=0) / x.std(axis=0, ddof=1)


def blocks(x, rng):
    n, width = x.shape
    length = 60
    m = (n + length - 1) // length
    lens = np.array([length] * (m - 1) + [n - (m - 1) * length])
    z = np.vstack((x, x[:length]))
    sums = np.vstack([np.zeros(width * 2), np.cumsum(np.c_[z, z * z], axis=0)])
    for _ in range(niter // 250):
        a = rng.integers(0, n, (250, m))
        s, q = np.split((sums[a + lens] - sums[a]).sum(axis=1), 2, axis=1)
        yield (s / n) * np.sqrt(252 * (n - 1) / (q - s * s / n))


def report(p, f, metric, sim):
    assert sim.shape == (niter, 4)
    obs = [float(point(k, f, p)[metric]) for k in labels]
    for j, k in enumerate(labels[:-1]):
        diff = sim[:, -1] - sim[:, j]
        lo, hi = np.percentile(diff, [2.5, 97.5])
        intervals.append(
            dict(
                fund=f,
                period=p,
                ref=k,
                metric=metric,
                delta=obs[-1] - obs[j],
                lo=lo,
                hi=hi,
                positive=100 * (diff > 0).mean(),
            )
        )


for p, mask in periods.items():
    x = np.column_stack([daily[k][mask] for k in specs])
    report(
        p, "finite", "sharpe", np.vstack(list(blocks(x, np.random.default_rng(602))))
    )
    for yr in sorted(set(year[mask])):
        sample = x[year[mask] != yr]
        sharp = sr(sample)
        for j, k in enumerate(labels):
            annual.append(
                dict(
                    period=p,
                    omitted=int(yr),
                    key=k,
                    sharpe=sharp[j],
                    advantage=sharp[j] - sharp[0],
                    ret=((1 + sample[:, j]).prod() - 1) * 100,
                )
            )
    months = sorted({d[:7] for i, d in enumerate(days) if mask[i]})
    assert len(months) % 3 == 0
    rng = np.random.default_rng(603)
    metrics = [
        "mean_net_pct",
        "low_pct",
        "low_loss_pct",
        "loss_pct",
        "peak30_pct",
        "peak50_pct",
        "peak100_pct",
    ]
    for f in ("finite", "unlimited"):
        v = np.zeros((len(months), len(labels), 1 + len(metrics)))
        for t in trades:
            if t["fund"] != f or not t["exit"] or t["entry"][:7] not in months:
                continue
            v[months.index(t["entry"][:7]), labels.index(t["key"])] += [
                1,
                float(t["net_pct"]),
                *(100 * int(t[s]) for s in ("low", "low_loss", "loss")),
                *(100 * bool(t["day" + str(i)]) for i in (30, 50, 100)),
            ]
        for i, k in enumerate(labels):
            obs = v[:, i].sum(axis=0)
            np.testing.assert_allclose(
                obs[1:] / obs[0], [float(point(k, f, p)[m]) for m in metrics], atol=1e-8
            )
        draws = []
        for _ in range(niter // 250):
            sample = (
                rng.integers(0, len(months), (250, len(months) // 3, 1)) + np.arange(3)
            ) % len(months)
            weights = np.array(
                [
                    np.bincount(a, minlength=len(months))
                    for a in sample.reshape(250, -1)
                ],
                float,
            )
            z = (weights @ v.reshape(len(months), -1)).reshape(250, len(labels), -1)
            assert z[:, :, 0].min() > 0
            draws.append(z[:, :, 1:] / z[:, :, :1])
        draws = np.concatenate(draws, axis=0)
        for i, m in enumerate(metrics):
            report(p, f, m, draws[:, :, i])
        controls = [
            q
            for q in allbooks
            if q["period"] == p and q["fund"] == f and q["key"].startswith("random")
        ]
        assert len(controls) == 100
        for k in specs:
            obs = point(k, f, p)
            beats.append(
                dict(
                    key=k,
                    period=p,
                    fund=f,
                    **{
                        m: sum(
                            float(obs[m]) < float(q[m])
                            if m in ("loss_pct", "low_pct", "low_loss_pct")
                            else float(obs[m]) > float(q[m])
                            for q in controls
                        )
                        for m in metrics + ["ret", "sharpe"]
                    },
                )
            )
        ww = read(OUT / "rolling.csv")
        for k in labels[:-1]:

            def roll(name, ww=ww, p=p, f=f):
                return {
                    q["end"]: float(q["sharpe"])
                    for q in ww
                    if q["period"] == p and q["key"] == name and q["fund"] == f
                }

            a, b = roll("TW8"), roll(k)
            assert set(a) == set(b)
            rolling.append(
                dict(
                    period=p,
                    fund=f,
                    ref=k,
                    windows=len(a),
                    outperform=sum(a[d] > b[d] for d in a),
                    min_adv=min(a[d] - b[d] for d in a),
                )
            )
for k in specs:
    full, post = [point(k, "finite", p) for p in ("full", "2022+")]
    passed = float(full["dd"]) >= -25 and all(
        float(r["sharpe"]) > 1 and float(r["rate"]) >= 80 for r in (full, post)
    )
    gates.append(
        dict(
            key=k,
            full=full["sharpe"],
            post=post["sharpe"],
            full_dd=full["dd"],
            post_dd=post["dd"],
            full_rate=full["rate"],
            post_rate=post["rate"],
            full_min=full["minimum"],
            post_min=post["minimum"],
            passed=passed,
        )
    )
for name, data in [
    ("intervals", intervals),
    ("leave_year", annual),
    ("gates", gates),
    ("control_beats", beats),
    ("rolling_beats", rolling),
]:
    write(name + ".csv", data)
print(
    "10,000 joint resamples per test.",
    [g["key"] for g in gates if g["passed"]],
    "passed.",
)
