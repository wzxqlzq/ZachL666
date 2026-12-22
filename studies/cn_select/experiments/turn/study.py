"""State attribution, actual account outcomes and uncertainty on unchanged net daily returns."""

import numpy as np
from math import sqrt
from settings import OUT, BASE, SRC, read, write, specs


def sharpe(r):
    return np.mean(r, axis=0) / np.std(r, axis=0, ddof=1) * np.sqrt(252)


def total(r):
    return (np.prod(1 + r, axis=0) - 1) * 100


def dd(r):
    nav = np.vstack([np.ones((1, r.shape[1])), np.cumprod(1 + r, axis=0)])
    return (nav / np.maximum.accumulate(nav, axis=0) - 1).min(axis=0) * 100


def interval(r):
    return dict(
        ret=total(r),
        annual=(np.prod(1 + r, axis=0) ** (252 / len(r)) - 1) * 100,
        vol=np.std(r, axis=0, ddof=1) * sqrt(252) * 100,
        dd=dd(r),
        sharpe=sharpe(r),
    )


def boot(x, period, keys, length, seed):
    # Sums of contiguous, circular, jointly sampled blocks. Trim the final block.
    rng = np.random.default_rng(seed)
    n = len(x)
    count = (n + length - 1) // length
    z = np.vstack([x, x[:length]])
    matrix = np.vstack(
        [np.zeros(2 * len(keys)), np.cumsum(np.hstack([z, z * z]), axis=0)]
    )
    offsets = np.array([length] * (count - 1) + [n - (count - 1) * length])
    out = []
    for _ in range(40):
        j = rng.integers(0, n, (250, count))
        v = (matrix[j + offsets] - matrix[j]).sum(axis=1)
        s, q = np.split(v, 2, axis=1)
        out.append(s / n * np.sqrt(252 * (n - 1) / (q - s * s / n)))
    sh = np.vstack(out)
    obs = sharpe(x)
    rows = []
    for i, j in (
        [(i, None) for i in range(len(keys))]
        + [(i, 0) for i in range(1, len(keys))]
        + [(keys.index("T4"), keys.index("Rpos"))]
    ):
        a = obs[i] if j is None else obs[i] - obs[j]
        y = sh[:, i] if j is None else sh[:, i] - sh[:, j]
        lo, med, hi = np.quantile(y, [0.025, 0.5, 0.975])
        rows.append(
            dict(
                period=period,
                block=length,
                n=10000,
                seed=seed,
                metric=keys[i] if j is None else keys[i] + "-" + keys[j],
                value=a,
                lo=lo,
                median=med,
                hi=hi,
            )
        )
    return rows


def run():
    keys = list(specs)
    dirs = {k: OUT / "cases" / k for k in keys}
    m = len(keys)
    idx = m
    obs = read(SRC / "market.csv")
    days = [r["day"] for r in obs]
    states = {
        f: np.array([r[f] for r in obs]) for f in ["market", "ma_state", "vol_state"]
    }
    random = read(BASE / "CN_10_equity.csv")
    assert [r["day"] for r in random] == days
    paths = []
    usage = []
    for k in keys:
        curve = read(dirs[k] / "equity_curve.csv")
        assert [r["time"][:10] for r in curve] == days
        value = [float(t["equity"]) for t in curve]
        assert (
            abs(
                1e7
                + sum(float(t["net_pnl"]) for t in read(dirs[k] / "trades.csv"))
                - value[-1]
            )
            < 1e-5
        )
        paths.append(value)
        usage.append([float(t["usage_pct"]) for t in curve])
    usage = np.array(usage).T
    rv = np.array([[float(v[str(i)]) for i in range(1, 101)] for v in random])
    prices = [float(q["close"]) for q in obs]
    nav = np.vstack(
        [
            np.array([1e7] * m + [float(obs[0]["prior"])] + [1e7] * 100),
            np.column_stack([*paths, prices, rv]),
        ]
    )
    ret = np.diff(nav, axis=0) / nav[:-1]
    assert len(days) == 2417
    np.testing.assert_allclose(
        ret[:, idx], [float(r["index_return"]) for r in obs], atol=1e-12
    )
    y = np.array([int(d[:4]) for d in days])
    recent = np.flatnonzero(y >= 2022)[0]
    periods = {"all": (0, len(days)), "pre": (0, recent), "post": (recent, len(days))}
    labels = keys + ["index", "random"]

    def pick(a, i):
        return a[i] if i <= idx else float(np.median(a[idx + 1 :]))

    segments, conditions, annual, leave, windows, rolling, months, uncertainty = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )

    def describe(a, b, period):
        x = ret[a:b]
        stats = interval(x)
        for i, k in enumerate(labels):
            row = dict(
                period=period,
                key=k,
                start_day=days[a],
                end_day=days[b - 1],
                n=b - a,
                **{f: pick(v, i) for f, v in stats.items()},
                wins=sum(stats["sharpe"][idx + 1 :] < stats["sharpe"][i])
                if i <= idx
                else "",
                amount=pick(nav[b] - nav[a], i) if k != "index" else "",
                balance=pick(nav[b], i) if k != "index" else "",
                avg_usage=np.mean(usage[a:b, i]) if i < m else "",
            )
            yield row

    ends = [
        i + 1
        for i, d in enumerate(days)
        if i == len(days) - 1 or d[:7] != days[i + 1][:7]
    ]
    for per, (a, b) in periods.items():
        segments.extend(describe(a, b, per))
        for method, st in states.items():
            compound = np.ones(ret.shape[1])
            for state in (
                ["low", "high"] if method == "vol_state" else ["up", "flat", "down"]
            ):
                mask = st[a:b] == state
                rows = ret[a:b][mask]
                sh = sharpe(rows)
                t = total(rows)
                compound *= 1 + t / 100
                episodes = int(mask[0]) + int(np.sum(mask[1:] & ~mask[:-1]))
                for i, k in enumerate(labels):
                    conditions.append(
                        dict(
                            period=per,
                            method=method,
                            state=state,
                            key=k,
                            n=len(rows),
                            episodes=episodes,
                            sharpe=pick(sh, i),
                            linked=pick(t, i),
                            mean_bp=pick(rows.mean(axis=0) * 1e4, i),
                            vol=pick(
                                np.std(rows, axis=0, ddof=1) * np.sqrt(252) * 100, i
                            ),
                            wins=int(sum(sh[idx + 1 :] < sh[i])) if i <= idx else "",
                            avg_usage=np.mean(usage[a:b, i][mask]) if i < m else "",
                        )
                    )
            np.testing.assert_allclose(compound, nav[b] / nav[a], atol=1e-9)
        for yr in np.unique(y[a:b]):
            sel = y == yr
            if per == "all":
                locs = np.nonzero(sel)[0]
                annual.extend(describe(locs[0], locs[-1] + 1, str(yr)))
            rest = ret[a:b][~sel[a:b]]
            s = sharpe(rest)
            t = total(rest)
            for i, k in enumerate(labels):
                leave.append(
                    dict(period=per, year=yr, key=k, sharpe=pick(s, i), ret=pick(t, i))
                )
        for n in [252, 504, 756]:
            group = []
            for j in ends:
                if j - n < a or j > b:
                    continue
                sh = sharpe(ret[j - n : j])
                group.append([pick(sh, i) for i in range(len(labels))])
                windows.append(
                    dict(
                        period=per,
                        n=n,
                        first=days[j - n],
                        end=days[j - 1],
                        **dict(zip(labels, group[-1], strict=True)),
                    )
                )
            for i, k in enumerate(labels):
                v = np.array(group)[:, i]
                rolling.append(
                    dict(
                        period=per,
                        n=n,
                        key=k,
                        count=len(v),
                        hits=int(sum(v > 1)),
                        rate=100 * np.mean(v > 1),
                        minimum=min(v),
                        p25=np.quantile(v, 0.25),
                        median=np.median(v),
                        maximum=max(v),
                        latest=v[-1],
                    )
                )
        if per != "pre":
            for length in [20, 60]:
                uncertainty.extend(
                    boot(ret[a:b, :m], per, keys, length, 4717 + a + length)
                )
    ref = read(BASE / "CN_10_trials.csv")
    np.testing.assert_allclose(
        sharpe(ret[:, idx + 1 :]), [float(q["sharpe"]) for q in ref], atol=1e-10
    )
    np.testing.assert_allclose(
        nav[-1, idx + 1 :], [float(q["final_equity"]) for q in ref], atol=1e-6
    )
    for j in ends:
        x = {"day": days[j - 1]}
        for f, z in [
            ("full", nav[j] / nav[0]),
            ("post", nav[j] / nav[recent] if j >= recent else None),
        ]:
            for i, k in enumerate(labels):
                x[f + "_" + k] = pick(z, i) if z is not None else ""
        months.append(x)
    for name, rows in [
        ("periods", segments),
        ("conditions", conditions),
        ("annual", annual),
        ("omit_year", leave),
        ("windows", windows),
        ("rolling", rolling),
        ("monthly", months),
        ("bootstrap", uncertainty),
    ]:
        write(name + ".csv", rows)
    print("Reconciled equity curves, P&L and regime returns.", flush=True)


if __name__ == "__main__":
    run()
