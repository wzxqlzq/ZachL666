"""Pre-register, build ex-aware lagged features and profile the frozen signal funnel."""

from collections import defaultdict
from datetime import date
from pathlib import Path
import json
from statistics import stdev
import sys

import duckdb
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from studies.cn_trade.experiments.round1 import CONFIG, DATA
from studies.cn_trade.experiments.prepare_round2 import check, calendar, load, snap
from studies.cn_trade.validation.round1 import rows, save, same
from studies.cn_trade.strategies.round6 import FIELDS, NAMES, PAIRS, ratio
from studies.manage import digest
from vnpy_research.data.actions import load_actions
from vnpy_research.reporting import write_json


def freeze(run):
    check(run)
    prior = run.parent / "006"
    assert (
        digest(prior / "forward.json")
        == "b3ee399134e2527fa168822ff798dea6f68027d6bc3c1787d568c6dc322dd0a7"
    )
    assert digest(run / "inputs.json") == digest(prior / "inputs.json")
    assert json.loads((prior / "forward.json").read_bytes())["config"] == CONFIG
    for row in (prior / "SHA256SUMS").read_text().splitlines():
        val, name = row.split("  ", 1)
        assert digest(prior / name) == val
    snap(
        run,
        "strategies/round2.py",
        "strategies/round3.py",
        "strategies/round4.py",
        "strategies/round5.py",
        "strategies/round6.py",
        "experiments/round2.py",
        "experiments/round6_plan.md",
        "experiments/profile_round6.py",
    )
    files = {
        n: digest(prior / n)
        for n in ("forward.json", "run.json", "design.json", "SHA256SUMS")
    }
    write_json(
        run / "design.json",
        dict(
            plan=digest(run / "source/experiments/round6_plan.md"),
            config=CONFIG,
            controls=files,
            cases=NAMES,
            pairs=PAIRS,
            seed=20261219,
            draws=5000,
            blocks=[60, 20, 120],
            python=sys.version,
        ),
    )


def scales(r):
    return np.stack(
        [
            r.std(axis=-1, ddof=1),
            np.sqrt((np.maximum(r, 0) ** 2).mean(axis=-1)),
            np.sqrt((np.minimum(r, 0) ** 2).mean(axis=-1)),
        ],
        axis=-1,
    )


def shift(x, d):
    return x[d] if 0 <= d < len(x) else np.full(3, np.nan)


def history(run, index, stocks):
    raw = np.load(run / "cache/daily.npy", mmap_mode="r", allow_pickle=False)
    dates = sorted(index)
    prefix = defaultdict(list)
    with duckdb.connect(
        config={
            "threads": 1,
            "memory_limit": "64MB",
            "temp_directory": str(run / "tmp"),
        }
    ) as db:
        cur = db.execute(
            """SELECT symbol,d,h,c FROM read_parquet(?) WHERE d<? AND symbol IN (SELECT unnest(?))
        AND quality NOT IN ('suspended','quarantine','no_volume') AND v>0""",
            [str(DATA / "CN.parquet"), dates[0], stocks],
        )
        while batch := cur.fetchmany(1024):
            for s, d, h, c in batch:
                prefix[s].append((d, round(h, 2), round(c, 2)))
    ex = defaultdict(list)
    for d, events in sorted(
        load_actions(DATA, set(stocks), date(2016, 1, 1), dates[-1]).items()
    ):
        for a in events:
            ex[a.symbol].append((d, a.multiplier))
    for j, s in enumerate(stocks):
        older = sorted(prefix.pop(s, []))
        valid = np.flatnonzero(raw[j, :, 4] > 0)
        dlist = [t[0] for t in older] + [dates[t] for t in valid]
        assert dlist == sorted(set(dlist))
        c = np.array([v[2] for v in older] + raw[j, valid, 3].tolist())
        high = np.array([v[1] for v in older] + raw[j, valid, 1].tolist())
        factors = np.ones(len(dlist) + 1)
        from bisect import bisect_left

        for day, mul in ex[s]:
            factors[bisect_left(dlist, day)] *= mul
        factor = np.cumprod(factors[:-1])
        days = np.array([t.toordinal() for t in dlist])
        yield j, days, high / factor, c / factor, len(older)


def make_features(run):
    _, sessions, index, stocks = calendar()
    dates = sorted(sessions)
    pos = [day.toordinal() for day in dates]
    shape = (len(dates), len(stocks))
    lag = np.full((*shape, 6), np.nan)
    details = np.full((*shape, 7), np.nan)
    tradable = np.zeros(shape, dtype=bool)
    breakout = tradable.copy()
    extra = 0
    checked = 0
    for j, days, high, c, old in history(run, index, stocks):
        extra += old
        r = c[1:] / c[:-1] - 1.0
        loc = np.searchsorted(days, pos)
        valid = np.flatnonzero(
            (loc < len(c)) & (days[loc.clip(max=len(c) - 1)] == pos) & (loc >= 55)
        )
        tradable[valid, j] = True
        levels = sliding_window_view(high, 55).max(axis=1)
        breakout[valid, j] = c[loc[valid]] > levels[loc[valid] - 55] + 1e-9
        for n, start in [(20, 0), (120, 3)]:
            if len(r) < n:
                continue
            windows = scales(sliding_window_view(r, n))
            ok = loc > n
            lag[ok, j, start : start + 3] = windows[loc[ok] - 1 - n]
            for i in np.flatnonzero(ok)[::71]:
                z = r[loc[i] - 1 - n : loc[i] - 1].tolist()
                same(stdev(z), lag[i, j, start])
                for sign, offset in [(1, 1), (-1, 2)]:
                    same(
                        (sum(max(sign * x, 0) ** 2 for x in z) / n) ** 0.5,
                        lag[i, j, start + offset],
                    )
                checked += 1
            if n == 20:
                u = loc[valid]
                details[valid, j, 0] = r[u - 1]
                details[valid, j, 1:4] = windows[u - 20]
                after = valid[u + 20 < len(c)]
                details[after, j, 4:7] = windows[loc[after]]
    target = run / "cache/lagged.npy"
    with target.open("xb") as f:
        np.save(f, lag, allow_pickle=False)
    write_json(
        run / "features.json",
        dict(
            lagged=digest(target), extra_bars=extra, fields=FIELDS, crosschecks=checked
        ),
    )
    print(
        extra, "additional warm-up bars", checked, "scale windows checked", flush=True
    )
    return dates, stocks, lag, details, tradable, breakout


def describe(values):
    x = np.array(values)
    x = x[np.isfinite(x)]
    qs = np.quantile(x, [0.1, 0.25, 0.5, 0.75, 0.9])
    return dict(
        n=len(x),
        avg=float(x.mean()),
        p10=qs[0],
        p25=qs[1],
        median=qs[2],
        p75=qs[3],
        p90=qs[4],
        over1=float(np.mean(x > 1)),
    )


def main(run):
    freeze(run)
    dates, stocks, lag, details, tradable, breakout = make_features(run)
    h, schedule = load(run)
    si = {s: i for i, s in enumerate(stocks)}
    di = {d: i for i, d in enumerate(dates)}
    pools = np.zeros(tradable.shape, dtype=bool)
    past = h.completed(55)
    for d, i in di.items():
        h.rebase(past, d)
        if d in schedule:
            pool = schedule[d].symbols
        for s in pool:
            j = si[s]
            pools[i, j] = True
            b = h.daily[s].get(d)
            valid = b is not None and b.volume > 0 and len(past[s]) >= 55
            assert not valid or tradable[i, j]
            tradable[i, j] = valid
            if valid:
                assert (
                    b.close_price > max(q.high_price for q in past[s][-55:])
                ) == breakout[i, j], (d, s)
        h.complete(past, d, 55)
    root = run.parent / "006/accounts/base/F10"

    def point(v):
        return di[date.fromisoformat(v[:10])]

    def points(mask):
        return list(zip(*np.nonzero(mask), strict=True))

    eligible = tradable & pools
    candidates = points(eligible)
    breaks = points(eligible & breakout)
    sparse = []
    last = {}
    for i, j in breaks:
        if i - last.get(j, -100) > 40:
            sparse.append((i, j))
            last[j] = i
    buys = [o for o in rows(root / "orders.csv") if o["side"] == "BUY"]
    filled = [o for o in buys if o["status"] == "FILLED"]
    sig = [(point(o["signal_time"]), si[o["symbol"]]) for o in buys]
    accepted = [(point(o["signal_time"]), si[o["symbol"]]) for o in filled]
    actual = [(point(o["time"]), si[o["symbol"]]) for o in filled]
    assert set(sig) <= set(breaks) and len(accepted) == 243
    held = []
    for t in rows(root / "trades.csv"):
        j = si[t["symbol"]]
        end = point(t["exit_time"]) if t["exit_time"] else len(dates)
        held.extend((i, j) for i in range(point(t["entry_time"]), end))
    assert len(held) == sum(
        int(t["positions"]) for t in rows(root / "equity_curve.csv")
    )
    groups = dict(
        candidate=candidates,
        breakout=breaks,
        spaced=sparse,
        signal=sig,
        filled_signal=accepted,
        buy=actual,
        holding=held,
    )
    med = np.array(
        [np.median(lag[i, eligible[i], :3], axis=0) for i in range(len(dates))]
    )

    def record(group, i, j):
        x = lag[i, j]
        return dict(
            stage=group,
            day=dates[i],
            symbol=stocks[j],
            **dict(zip(FIELDS, x, strict=True)),
            **{f + "_ratio": ratio(x, n) for n, f in enumerate(FIELDS[:3])},
            **{f + "_pool": x[n] / med[i, n] for n, f in enumerate(FIELDS[:3])},
        )

    stages = []
    events = []
    archive = []
    for tag, start in [("all", 0), ("post", di[date(2022, 1, 4)])]:
        for group, pts in groups.items():
            sample = [record(group, i, j) for i, j in pts if i >= start]
            if tag == "all":
                archive.extend(sample)
            for col in list(sample[0])[3:]:
                vals = [float(r[col]) for r in sample if r[col] is not None]
                stages.append(
                    dict(
                        period=tag,
                        stage=group,
                        observations=len(sample),
                        metric=col,
                        **describe(vals),
                    )
                )
            if group not in ("breakout", "spaced", "filled_signal"):
                continue
            eligible_pts = [
                (i, j)
                for i, j in pts
                if i >= start and np.isfinite(details[i, j]).all()
            ]
            for z, name in enumerate(FIELDS[:3]):
                x = np.array(
                    [
                        [
                            lag[i, j, z],
                            details[i, j, 1 + z],
                            details[i, j, 4 + z],
                            details[i, j, 0],
                        ]
                        for i, j in eligible_pts
                    ]
                )
                pre, now, post, move = x.T
                events.append(
                    dict(
                        period=tag,
                        stage=group,
                        metric=name,
                        n=len(x),
                        total=len(sample),
                        pre=np.median(pre),
                        incl=np.median(now),
                        post=np.median(post),
                        change=np.median(post - pre),
                        rise=np.mean(post > pre),
                        jump=np.median(move),
                    )
                )
    save(run / "stages.csv", stages)
    save(run / "events.csv", events)
    save(run / "profile_rows.csv", archive)
    observations = []
    for i, j in breaks:
        x = details[i, j]
        observations.append(
            dict(
                day=dates[i],
                symbol=stocks[j],
                ret=x[0],
                **dict(
                    zip(
                        [
                            "pre_s",
                            "pre_up",
                            "pre_down",
                            "incl_s",
                            "incl_up",
                            "incl_down",
                            "post_s",
                            "post_up",
                            "post_down",
                        ],
                        [*lag[i, j, :3], *x[1:]],
                        strict=True,
                    )
                ),
            )
        )
    save(run / "event_rows.csv", observations)
    print({k: len(v) for k, v in groups.items()}, flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
