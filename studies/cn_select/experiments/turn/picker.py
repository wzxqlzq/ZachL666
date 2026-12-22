"""Weekly point-in-time ranks. No account state enters selection."""

import numpy as np
import duckdb
from settings import DATA, SRC, read, write


def rank(x):
    # Average rank for ties. Rank 1 is best.
    _, inv, cnt = np.unique(x, return_inverse=True, return_counts=True)
    return (np.cumsum(cnt) - 0.5 * (cnt - 1))[inv]


def history_features(bars):
    # Each row is right aligned to the weekly as-of close. A scored
    # breakout has 55 comparison bars, 10 earlier tests and 10 later closes.
    n = len(bars)
    length = np.array([len(b) for b in bars])
    c, h, lows = [np.full((n, 327), np.nan) for _ in range(3)]
    for i, b in enumerate(bars):
        c[i, -len(b) :] = [x.close_price for x in b]
        h[i, -len(b) :] = [x.high_price for x in b]
        lows[i, -len(b) :] = [x.low_price for x in b]
    ceiling = np.lib.stride_tricks.sliding_window_view(h[:, :-1], 55, axis=1).max(
        axis=-1
    )
    breaks = c[:, 55:] > ceiling
    early = np.lib.stride_tricks.sliding_window_view(breaks[:, :-11], 10, axis=1).any(
        axis=-1
    )
    mature = np.arange(65, 317)[None, :] >= (327 - length + 65)[:, None]
    first = breaks[:, 10:-10] & ~early & mature
    success = c[:, 75:] > ceiling[:, 10:-10]
    count = first.sum(axis=1)
    held = (first & success).sum(axis=1)
    assert (held <= count).all() and first.shape == (n, 252)
    prev = c[:, -101:-21]
    tr = np.maximum(h[:, -100:-20], prev) - np.minimum(lows[:, -100:-20], prev)
    v = np.nanmean(tr / prev, axis=1)
    return dict(
        bars=length,
        v80=v,
        ma20=c[:, -20:].mean(axis=1),
        ma_lag10=c[:, -30:-10].mean(axis=1),
        ma_lag20=c[:, -40:-20].mean(axis=1),
        observed=count,
        held=held,
        rate=(held + 1) / (count + 2),
    )


def build(ctx):
    _, _, h, cal = ctx
    prior = {d: (asof, u) for d, asof, u, f in cal if f}
    past = h.completed(327)
    with duckdb.connect(config={"threads": 1}) as db:
        levels = {
            d: c
            for d, c in db.execute(
                "select d,c from read_parquet(?) where symbol='CSI300' and quality='traded'",
                [str(DATA / "CN.parquet")],
            ).fetchall()
        }
    panels = {}
    for d in sorted(h.sessions):
        if d in prior:
            a, pool = prior[d]
            names = np.array(sorted(s for s in pool if len(past[s]) >= 100))
            bars = [past[s] for s in names]
            assert a < d and all(b[-1].datetime.date() == a for b in bars)
            last = [b[-100:] for b in bars]
            c = np.array([[v.close_price for v in b] for b in last])
            hi = np.array([[v.high_price for v in b] for b in last])
            lo = np.array([[v.low_price for v in b] for b in last])
            tr = np.maximum(hi[:, 1:], c[:, :-1]) - np.minimum(lo[:, 1:], c[:, :-1])
            price = c[:, -60:]
            pain = np.sqrt(
                ((1 - price / np.maximum.accumulate(price, axis=1)) ** 2).mean(axis=1)
            )
            z = np.stack(
                [tr[:, -40:].mean(axis=1) / c[:, -1], -c[:, -1] / hi.max(axis=1), pain],
                axis=1,
            )
            raw = np.argsort(np.argsort(z, axis=0, kind="stable"), axis=0)
            scores = raw @ np.array([10, 4, 4])

            # At most two stocks omitted in stress tests. W4 rankings are
            # frozen before exclusions, so only the first 32 can ever qualify.
            top = np.argsort(scores, kind="stable")[:32]
            names = names[top]
            bars = [bars[i] for i in top]
            c = c[top]
            indices = np.array(
                [[levels[t.datetime.date()] for t in b[-81::5]] for b in bars]
            )
            rs = c[:, -81::5] / indices
            beat = (np.diff(rs, axis=1) > 0).mean(axis=1)
            relative = rs[:, -1] / rs[:, 0] - 1
            feat = history_features(bars)
            feat.update(
                relative=relative,
                beat=beat,
                stock20=c[:, -1] / c[:, -21] - 1,
                wins20=(np.diff(rs[:, -5:], axis=1) > 0).sum(axis=1),
            )
            for short in (10, 20, 30):
                split = -1 - short // 5
                feat[f"prior{80 - short}"] = rs[:, split] / rs[:, 0] - 1
                feat[f"recent{short}"] = rs[:, -1] / rs[:, split] - 1
            panels[d] = (a, names, scores[top], feat)
        h.rebase(past, d)
        h.complete(past, d, 327)
    assert len(panels) == 510
    return panels


def cross(x, y):
    # Missing returns are excluded pair by pair. At least 48 of 60 joint returns.
    u = np.isfinite(x).astype(float)
    v = np.isfinite(y).astype(float)
    x = np.nan_to_num(x)
    y = np.nan_to_num(y)
    n = u @ v.T
    s = x @ v.T
    t = u @ y.T
    den = np.sqrt(
        np.maximum(0, n * ((x * x) @ v.T) - s * s)
        * np.maximum(0, n * (u @ (y * y).T) - t * t)
    )
    return np.clip(
        np.divide(
            n * (x @ y.T) - s * t,
            den,
            out=np.ones_like(n),
            where=(n >= 48) & (den > 1.0e-14),
        ),
        -1,
        1,
    )


def first(scores, corr):
    chosen = []
    for _ in range(10):
        mask = np.ones(30, dtype=bool)
        mask[chosen] = False
        if chosen:
            mx = corr[:, chosen].max(axis=1)
            good = mask & (mx <= 0.80)
            mask = good if good.any() else (mask & (mx == mx[mask].min()))
        chosen.append(int(np.argmin(np.where(mask, scores, np.inf))))
    return chosen


def factors(z):
    rs = rank(rank(-z["relative"]) + rank(-z["beat"]))
    cost = np.arange(30) * 29 + 4 * (rs - 1)

    # Binary preferences have exactly w points of advantage. Encoding
    # them at ranks 1 and 30 lets all jobs share integer score units.
    signals = {
        f"turn{n}": (z[f"prior{80 - n}"] < 0) & (z[f"recent{n}"] > 0)
        for n in (10, 20, 30)
    }
    signals["absolute"] = signals["turn20"] & (z["stock20"] > 0)
    signals["consistent"] = signals["turn20"] & (z["wins20"] >= 3)
    signals["recentpos"] = z["recent20"] > 0
    signals["lowturn"] = (
        (z["v80"] <= np.median(z["v80"]))
        & (z["ma20"] > z["ma_lag10"])
        & (z["ma_lag10"] <= z["ma_lag20"])
        & signals["recentpos"]
    )
    x = {k: np.where(mask, 1, 30) for k, mask in signals.items()}
    x["base"] = np.ones(30)
    x["reliable"] = rank(-z["rate"])
    return cost, x


def schedules(panels, ret, jobs, stage):
    control = {
        x["week"]: tuple(x["ordered"].split(",")) for x in read(SRC / "ordered.csv")
    }
    ix, day, returns = ret
    ranks = {k: {} for k in jobs}
    roles = {k: {} for k in jobs}
    log = []
    details = []
    for d, values in panels.items():
        prior, names, w4, feat = values
        t = day[str(d)]
        assert day[str(prior)] == t - 1
        cache = {}
        original = control[str(d)]
        for key, ((factor, weight), omit) in jobs.items():
            if omit not in cache:
                top = np.flatnonzero(~np.isin(names, omit.split(",")))[:30]
                assert len(top) == 30 and (np.diff(w4[top]) >= 0).all()
                r = returns[[ix[s] for s in names[top]], t - 60 : t]
                z = {k: v[top] for k, v in feat.items()}
                cost, extra = factors(z)
                corr = cross(r, r)
                cache[omit] = (names[top], cost, extra, corr)
                if not omit:
                    for j, sym in enumerate(names[top]):
                        details.append(
                            dict(
                                week=d,
                                asof=prior,
                                symbol=sym,
                                w4_rank=j + 1,
                                base_cost=1 + cost[j] / 29,
                                **{k: v[j] for k, v in z.items()},
                                **{
                                    "rank_" + k: v[j]
                                    for k, v in extra.items()
                                    if k != "base"
                                },
                            )
                        )
            symbols, cost, extra, corr = cache[omit]
            chosen = first(cost + weight * (extra[factor] - 1), corr)
            selected = tuple(symbols[chosen])
            if key == "R4_long":
                assert selected == original
            assert len(set(selected)) == 10 and not set(omit.split(",")) & set(selected)
            ranks[key][d] = selected
            roles[key][d] = {
                s: ("shared" if s in original else "added") for s in selected
            }
            log.append(
                dict(
                    key=key,
                    week=d,
                    asof=prior,
                    excluded=omit,
                    ordered=",".join(selected),
                    added=",".join(s for s in selected if s not in original),
                    removed=",".join(s for s in original if s not in selected),
                    changed=len(set(selected) - set(original)),
                )
            )
    write(stage + "_weekly.csv", log)
    if details:
        write(stage + "_candidates.csv", details)
    return ranks, roles
