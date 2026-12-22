"""Pool-specific performance, paired interactions and expanding training diagnostics."""

from bisect import bisect_left
from collections import defaultdict
import numpy as np
from .cn_analysis import metrics, resample, MODES
from .common import read, load, seal
from .transfer_replay import MAIN, BOOKS, POOLS

CONTROLS = (*BOOKS[1:], "30A-26-FR")
YEARS = range(2021, 2027)
LIMIT = np.nextafter(0.30, 1.0)


def collect(storage, jobs):
    data, account, days, spec = {}, {}, None, None
    for job, pin in jobs.items():
        src = storage / job
        assert seal(src) == pin, job
        d = load(src / "sessions.json")
        s = load(src / "spec.json")
        if days is None:
            days, spec = d, s
        assert d == days and spec == s
        with np.load(src / "curves.npz") as z:
            ledger = read(src / "accounts.csv")
            assert set(z.files) == {x["tag"] for x in ledger}
            for x in ledger:
                key = (
                    x["scenario"],
                    int(x["year"]),
                    x["strategy"],
                    x["pool"],
                    x["case"],
                )
                nav = z[x["tag"]]
                assert (
                    np.isfinite(nav).all()
                    and nav.shape == (len(days) + 1,)
                    and (nav > 0).all()
                )
                assert (
                    int(x["gaps"]) == 0
                    and int(x["watch"]) == 0
                    and (
                        int(x["conversions"]) == 0
                        or (
                            x["strategy"].endswith("_trail13")
                            and int(x["conversions"]) == 1
                        )
                    )
                )
                if key in data:
                    assert (
                        np.array_equal(data[key], nav)
                        and account[key]["order_sha"] == x["order_sha"]
                    )
                account[key] = x
                data[key] = nav
    return days, spec, data, account


def panel(data, scenario="base", year=0):
    out = defaultdict(dict)
    for (kind, start, k, a, m), nav in data.items():
        if (kind, start) == (scenario, year):
            out[k][a, m] = nav
    assert all(set(x) == {(a, m) for a in POOLS for m in MODES} for x in out.values())
    return dict(out)


def block(days, start, end=None):
    return bisect_left(days, str(start)), len(days) if end is None else bisect_left(
        days, str(end)
    )


def value(nav, lo=0, hi=None):
    v = nav[lo:] if hi is None else nav[lo : hi + 1]
    assert len(v) > 2 and np.ptp(v) > 0
    return metrics(v)


def screen(curves, a, lo=0, hi=None):
    out = {}
    for k, x in curves.items():
        t = [value(x[a, m], lo, hi) for m in MODES]
        s = min(r["sharpe"] for r in t)
        dd = max(r["mdd"] for r in t)
        out[k] = dict(score=s, dd=dd, valid=int(dd <= LIMIT))
    return out


def winner(result):
    valid = [k for k, v in result.items() if v["valid"]]
    if not valid:
        raise ValueError("no eligible strategy in training")
    return min(valid, key=lambda k: (-result[k]["score"], k))


def classes(curves):
    """An equivalence class is defined by four identical daily NAV paths."""
    groups = defaultdict(list)
    for k, x in curves.items():
        groups[b"".join(x[a, m].tobytes() for a in POOLS for m in MODES)].append(k)
    return {k: min(g) for g in groups.values() for k in g}


def ranks(x):
    v = np.array(x)
    return np.array(
        [1 + np.count_nonzero(v > r) + (np.count_nonzero(v == r) - 1) / 2 for r in v]
    )


def cross_ranks(grid, lo=0, hi=None):
    poolscore = {a: screen(grid, a, lo, hi) for a in POOLS}
    reps = classes(grid)
    keys = sorted({k for k in reps.values()})
    allpass = [k for k in keys if all(poolscore[a][k]["valid"] for a in POOLS)]
    ranks_by_pool = {}
    for a in POOLS:
        data = poolscore[a]
        for collection, label in (
            (keys, "rank"),
            (list(grid), "raw_rank"),
            (allpass, "common_rank"),
        ):
            scores = [data[k]["score"] for k in collection]
            for k, n in zip(collection, ranks(scores), strict=True):
                data[k][label] = float(n)
        eligible = [k for k in keys if data[k]["valid"]]
        for k in eligible:
            data[k]["eligible_rank"] = 1 + sum(
                data[j]["score"] > data[k]["score"] for j in eligible
            )
        for k, v in data.items():
            for field in ["rank", "common_rank", "eligible_rank"]:
                v[field] = data[reps[k]].get(field, "")
        ranks_by_pool[a] = sum(data[k]["valid"] for k in keys)

    def correlation(collection):
        r = [ranks([poolscore[a][k]["score"] for k in collection]) for a in POOLS]
        return (
            float(np.corrcoef(r)[0, 1])
            if len(collection) > 2 and all(np.ptp(x) > 0 for x in r)
            else None
        )

    info = dict(
        raw=len(grid),
        unique=len(keys),
        common=len(allpass),
        corr=correlation(keys),
        raw_corr=correlation(list(grid)),
        common_corr=correlation(allpass),
        **ranks_by_pool,
    )
    return poolscore, reps, info


def paired(curves, controls=CONTROLS, blocksize=60, draws=5000):
    """Same bootstrap day indexes for all portfolios, max-t family of interactions."""
    tests = []
    for k in controls:
        for m in MODES:
            nav = np.stack([curves[s][p, m] for p in POOLS for s in [MAIN, k]], axis=1)
            raw = np.array([value(x)["sharpe"] for x in nav.T])
            sample, _ = resample(nav, blocksize, nrep=draws)
            assert np.isfinite(sample).all()
            delta = raw[0] - raw[1] - raw[2] + raw[3]
            sim = sample[:, 0] - sample[:, 1] - sample[:, 2] + sample[:, 3]
            ci = np.quantile(sim, [0.025, 0.975])
            info = dict(
                block=blocksize,
                control=k,
                case=m,
                CSI=raw[0] - raw[1],
                F300=raw[2] - raw[3],
                gap=delta,
                lo=ci[0],
                hi=ci[1],
            )
            for j, a in zip([0, 2], POOLS, strict=True):
                q = np.quantile(sample[:, j] - sample[:, j + 1], [0.025, 0.975])
                info[a + "_lo"], info[a + "_hi"] = q
            tests.append((info, sim))
    errors = np.stack([sim - info["gap"] for info, sim in tests], axis=1)
    scale = errors.std(axis=0, ddof=1)
    valid = scale > 1e-12
    critical = (
        float(np.quantile(np.abs(errors[:, valid] / scale[valid]).max(1), 0.95))
        if valid.any()
        else 0.0
    )
    return [
        dict(
            r,
            sim_lo=r["gap"] - critical * se,
            sim_hi=r["gap"] + critical * se,
            crit=critical,
        )
        for (r, _), se in zip(tests, scale, strict=True)
    ]


def select(grid, days):
    selections = []
    for yr in YEARS:
        start, h = block(days, yr, yr + 1)
        train = start - 60
        assert train > 3 * 230
        for a in POOLS:
            rank = screen(grid, a, 0, train)
            k = winner(rank)
            row = dict(
                year=yr,
                pool=a,
                train_last=days[train - 1],
                gap=start - train,
                start=days[start],
                end=days[h - 1],
                key=k,
                npass=sum(r["valid"] for r in rank.values()),
                **rank[k],
            )
            selections.append(row)
    return selections
