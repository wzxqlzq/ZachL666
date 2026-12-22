"""Weekly point-in-time ranks. No account state enters selection."""

import numpy as np
import duckdb
from settings import DATA, SRC, read, write


def rank(x):
    # Average rank for ties. Rank 1 is best.
    _, inv, cnt = np.unique(x, return_inverse=True, return_counts=True)
    return (np.cumsum(cnt) - 0.5 * (cnt - 1))[inv]


def build(ctx):
    _, _, h, cal = ctx
    prior = {d: (asof, u) for d, asof, u, f in cal if f}
    past = h.completed(120)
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
            indices = np.array(
                [[levels[t.datetime.date()] for t in b[-81::5]] for b in bars]
            )
            rs = c[:, -81::5] / indices
            beat = (np.diff(rs, axis=1) > 0).mean(axis=1)
            relative = rs[:, -1] / rs[:, 0] - 1

            # Use the last 80 completed stock bars and the same index endpoints.
            logs = np.log(rs)
            feat = dict(relative=relative, beat=beat)
            for short in (10, 20, 30):
                split = -1 - short // 5
                fast = (logs[:, -1] - logs[:, split]) / short
                slow = (logs[:, split] - logs[:, 0]) / (80 - short)
                feat[f"acc{short}"] = fast - slow
                if short == 20:
                    feat.update(recent=fast, prior60=slow)
            pos = np.diff(rs, axis=1) > 0
            feat["winacc"] = pos[:, -4:].mean(axis=1) - pos[:, :-4].mean(axis=1)
            v = tr / c[:, :-1]
            feat["v80"] = v[:, -90:-10].mean(axis=1)
            feat["lift"] = v[:, -10:].mean(axis=1) / np.maximum(feat["v80"], 1.0e-12)
            ceiling = np.array(
                [
                    max(t.high_price for t in b[-120:-20]) if len(b) >= 120 else np.nan
                    for b in bars
                ]
            )
            floor = np.array(
                [
                    min(t.low_price for t in b[-120:-20]) if len(b) >= 120 else np.nan
                    for b in bars
                ]
            )
            feat["width"] = ceiling / floor - 1
            feat["edge"] = c[:, -1] / ceiling
            panels[d] = (a, names, scores, feat)
        h.rebase(past, d)
        h.complete(past, d, 120)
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
    x = {k: rank(-z[k]) for k in ("recent", "acc10", "acc20", "acc30", "winacc")}
    x["base"] = np.ones(30)
    confirmed = (z["prior60"] > 0) & (z["acc20"] > 0)
    x["confirmed"] = rank(30 * (~confirmed) + x["acc20"])
    logdiff = np.abs(np.log(np.maximum(z["lift"], 1.0e-12) / 1.25))
    x["lift"] = rank(rank(z["v80"]) + rank(logdiff))
    ok = np.isfinite(z["edge"])
    x["platform"] = np.full(30, 15.5)
    if ok.sum() > 1:
        edge = z["edge"][ok]
        below = (edge >= 0.90) & (edge <= 1.0)
        raw = rank(z["width"][ok]) + rank(np.abs(np.log(edge)))
        x["platform"][ok] = 1 + 29 * (rank(60 * (~below) + raw) - 1) / (ok.sum() - 1)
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
                top = np.argsort(np.where(names != omit, w4, np.inf), kind="stable")[
                    :30
                ]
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
            assert len(set(selected)) == 10 and omit not in selected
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
