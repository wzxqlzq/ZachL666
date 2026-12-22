"""Report only frozen training winners. Rank correlations never enter selection."""

from pathlib import Path
import sys
import numpy as np
from .base import REF, read, write, load, dump, guard, seal
from .lock import (
    CASES,
    combine,
    summarize,
    groups,
    CURRENT,
    THREE,
    MAIN,
    perf,
    truncate,
    pick,
)
from .diagnose import episode
from bisect import bisect_left


def ranks(values):
    _, i, n = np.unique(values, return_inverse=True, return_counts=True)
    return (n.cumsum() - (n - 1) / 2)[i]


def correlation(a, b):
    if len(a) < 3 or np.ptp(a) == 0 or np.ptp(b) == 0:
        return None
    return float(np.corrcoef(ranks(a), ranks(b))[0, 1])


def paired(data, pairs, block=60, reps=5000):
    valid = [x for x in pairs if x[0]]
    idx = list(dict.fromkeys(k for pair in valid for k in pair))
    a = np.column_stack([nav for k in idx for nav in data[k]])
    ret = np.diff(a, axis=0) / a[:-1]
    n = len(ret)
    rng = np.random.default_rng(20261222)
    sample = rng.integers(n, size=(reps, (n + block - 1) // block))
    dev = ret - ret.mean(0)
    dev = np.vstack((dev, dev[:block]))
    sums = np.vstack([np.zeros(2 * ret.shape[1]), np.c_[dev, dev * dev].cumsum(0)])
    left = [idx.index(x) * 2 + j for x, y in valid for j in (0, 1)]
    right = [idx.index(y) * 2 + j for x, y in valid for j in (0, 1)]

    def delta(z):
        return z[..., left] - z[..., right]

    point = delta(np.sqrt(252) * ret.mean(0) / ret.std(axis=0, ddof=1))
    tail = (n - 1) % block + 1
    sizes = np.full(sample.shape[1], block)
    sizes[-1] = tail
    draws = []
    for t in range(0, reps, 60):
        ix = sample[t : t + 60]
        chunk = (sums[ix + sizes] - sums[ix]).sum(1)
        val, sq = np.split(chunk, 2, axis=1)
        sd = np.sqrt(np.maximum((sq - val**2 / n) / (n - 1), 1e-24))
        draws.append(delta(np.sqrt(252) * (ret.mean(0) + val / n) / sd))
    draws = np.vstack(draws)
    error = draws.std(0, ddof=1)
    z = np.divide(
        np.abs(draws - point), error, out=np.zeros_like(draws), where=error > 1e-12
    )
    critical = np.quantile(z.max(1), 0.95)
    return {
        (x, y, m): dict(
            delta=point[2 * i + j],
            low=point[2 * i + j] - critical * error[2 * i + j],
            high=point[2 * i + j] + critical * error[2 * i + j],
        )
        for i, (x, y) in enumerate(valid)
        for j, m in enumerate(CASES)
    }


def collect_training(lock, cut):
    rows = read(lock / ("scores_" + cut + ".csv"))
    index = {
        (r["strategy"], r["mode"]): {
            k: float(r[k]) for k in ("sharpe", "dd", "cagr", "total", "vol")
        }
        for r in rows
    }
    return index


def measure(t, k, m="sharpe"):
    func = max if m == "dd" else min
    return func(t[k, x][m] for x in CASES)


def select_rows(locked):
    return [(r["winner"], r["baseline"]) for r in locked if r["winner"]]


def run(root, ref, lock, test, late, early, last, supp, *retries):
    guard(root, ref)
    pins = load(lock / "pins.json")
    from .base import ROOT

    for k, h in pins.items():
        assert seal(ROOT / k) == h
    days, data, jobs, checks = combine([test, *retries])
    assert jobs == load(lock / "jobs.json") and len(data) == 791
    assert days[0] == "2020-01-02" and days[-1] == "2026-09-24"
    for a, b in zip(data[CURRENT], data["atr_main_2_plain"], strict=True):
        assert np.array_equal(a, b)
    checks.update(pins)
    checks[lock.name] = seal(lock)
    for f in (test, late, early, last, *retries):
        assert load(f / "lock.json") == dict(lock=lock.name, sha256=checks[lock.name])
    assert load(supp / "upstream.json") == dict(lock=checks[lock.name], fit=pins)
    checks[supp.name] = seal(supp)
    train = collect_training(lock, "2020")
    rows, info = summarize(data)
    testindex = {(r["strategy"], r["mode"]): r for r in rows}
    board = []
    for k, v in info.items():
        for mode in CASES:
            o = testindex[k, mode]
            i = train[k, mode]
            board.append(
                dict(
                    strategy=k,
                    pool=jobs[k]["pool"],
                    mode=mode,
                    **{"train_" + x: i[x] for x in i},
                    **{"test_" + x: o[x] for x in i},
                    delta_s=o["sharpe"] - i["sharpe"],
                    train_ok=measure(train, k, "dd") <= 0.30,
                    test_ok=v["worst"] <= 0.30,
                )
            )
    write(root / "all.csv", board)
    locked = read(lock / "locked_2020.csv")
    benchmarks = [
        ("atr_" + size + "_2_" + v, "atr_" + size + "_2_plain")
        for size in ("main", "small")
        for v in ("raw", "both", "cost", "lock", "layer", "covered")
    ]
    benchmarks += [(CURRENT, "CSI_" + MAIN), ("CSI_" + MAIN, "F300_" + MAIN)]
    for pool in ("CSI", "F300"):
        benchmarks.extend([(pool + "_" + s, pool + "_" + MAIN) for s in THREE[1:]])
    benchmarks += [(r["winner"], CURRENT) for r in locked if r["winner"]]
    for r in read(supp / "supplement.csv"):
        if r["group"] in ("沪深300", "自主300"):
            benchmarks.append((r["strategy"], r["strategy"].split("_")[0] + "_" + MAIN))
    benchmarks += [
        ("step_ref_dual25", t)
        for t in ("step_ref_dual", "step_n8_dual25", "CSI_" + MAIN)
    ]
    contrasts = list(dict.fromkeys(select_rows(locked) + benchmarks))
    ci = paired(data, contrasts)
    omit = []
    for y in range(2020, 2027):
        keep = np.array([not d.startswith(str(y)) for d in days])
        for k, b in contrasts:
            for j, m in enumerate(CASES):

                def trimmed(a, mask=keep):
                    v = (np.diff(a) / a[:-1])[mask]
                    return np.sqrt(252) * v.mean() / v.std(ddof=1)

                omit.append(
                    dict(
                        candidate=k,
                        baseline=b,
                        mode=m,
                        omit_year=y,
                        delta=trimmed(data[k][j]) - trimmed(data[b][j]),
                    )
                )
    write(root / "omit_year.csv", omit)
    write(
        root / "contrasts.csv",
        [dict(candidate=k, baseline=b, mode=m, **z) for (k, b, m), z in ci.items()],
    )
    tests = []
    table = []
    for r in locked:
        label, k, b = r["group"], r["winner"], r["baseline"]
        keys = groups()[label][1]
        rank = correlation(
            [measure(train, t) for t in keys], [info[t]["score"] for t in keys]
        )
        eligible = [t for t in keys if measure(train, t, "dd") <= 0.30]
        top = sorted(
            eligible,
            key=lambda t: (
                -measure(train, t),
                -measure(train, t, "cagr"),
                measure(train, t, "dd"),
                t,
            ),
        )[: (len(eligible) + 4) // 5]
        s = dict(
            **r,
            rank_corr=rank,
            retained=sum(info[t]["worst"] <= 0.3 for t in eligible),
            top_n=len(top),
            top_median=float(np.median([info[t]["score"] for t in top]))
            if top
            else None,
            all_median=float(np.median([info[t]["score"] for t in eligible]))
            if eligible
            else None,
        )
        s.update(
            train_sharpe=measure(train, k) if k else None,
            test_sharpe=info[k]["score"] if k else None,
            test_dd=info[k]["worst"] if k else None,
            baseline_score=info[b]["score"],
            baseline_dd=info[b]["worst"],
            rank_in_test=1
            + sum(info[t]["score"] > info[k]["score"] + 1e-12 for t in keys)
            if k
            else None,
            both_better=bool(
                k
                and info[k]["worst"] <= 0.30
                and all(ci[k, b, mode]["delta"] > 1e-10 for mode in CASES)
            ),
        )
        table.append(s)
        if k:
            for mode in CASES:
                tests.append(
                    dict(
                        **r,
                        mode=mode,
                        **{"train_" + x: y for x, y in train[k, mode].items()},
                        **{"test_" + x: testindex[k, mode][x] for x in train[k, mode]},
                        **{"base_" + x: testindex[b, mode][x] for x in train[k, mode]},
                        **ci[k, b, mode],
                    )
                )
    write(root / "families.csv", table)
    write(root / "winners.csv", tests)
    dump(root / "families.json", table)
    fit_days, paths, archive, _ = combine([ROOT / k for k in pins])
    assert jobs == archive
    _, traininfo = summarize(truncate(fit_days, paths, "2020"))
    distinct = {}
    for k in sorted(jobs):
        if not k.startswith("atr_small_"):
            distinct.setdefault(traininfo[k]["token"], k)
    samples = {"1000万去重": list(distinct.values())}
    samples.update(
        {key: lst for key, (_, lst) in groups().items() if "全部177组" in key}
    )
    pooled = []
    for label, keys in samples.items():
        best, count = pick(traininfo, keys)
        ordered = sorted(
            keys,
            key=lambda k: (
                -traininfo[k]["score"],
                -traininfo[k]["growth"],
                traininfo[k]["worst"],
                k,
            ),
        )
        q = (len(keys) + 4) // 5
        passed = [k for k in ordered if traininfo[k]["worst"] <= 0.30]
        retained = [k for k in passed if info[k]["worst"] <= 0.30]
        improved = [
            k
            for k in retained
            if all(
                testindex[k, m]["sharpe"] > testindex[CURRENT, m]["sharpe"] + 1e-10
                for m in CASES
            )
        ]
        if label == "1000万去重":
            audit = load(supp / "audit.json")["main"]
            assert (
                len(keys) == audit["distinct"]
                and best == audit["winner"]
                and count == audit["passed"]
            )
            write(
                root / "unique.csv",
                [
                    dict(
                        strategy=k,
                        train_hash=traininfo[k]["token"],
                        train_rank=i + 1,
                        train_s=traininfo[k]["score"],
                        train_dd=traininfo[k]["worst"],
                        test_s=info[k]["score"],
                        test_dd=info[k]["worst"],
                        retained=k in retained,
                        beat_current=k in improved,
                    )
                    for i, k in enumerate(ordered)
                ],
            )
        pooled.append(
            dict(
                group=label,
                count=len(keys),
                winner=best,
                passed=count,
                retained=len(retained),
                improved=len(improved),
                test_rank=1
                + sum(info[k]["score"] > info[best]["score"] + 1e-12 for k in keys)
                if best
                else None,
                eligible_rank=1
                + sum(info[k]["score"] > info[best]["score"] + 1e-12 for k in passed)
                if best
                else None,
                corr=correlation(
                    [traininfo[k]["score"] for k in keys],
                    [info[k]["score"] for k in keys],
                ),
                corr_ok=correlation(
                    [traininfo[k]["score"] for k in passed],
                    [info[k]["score"] for k in passed],
                ),
                top_n=q,
                top=np.median([info[k]["score"] for k in ordered[:q]]),
                all=np.median([info[k]["score"] for k in keys]),
                last=np.median([info[k]["score"] for k in ordered[-q:]]),
            )
        )
    dump(root / "pooled.json", pooled)
    write(root / "pooled.csv", pooled)
    ddrows = []
    for k, pair in data.items():
        for x, m in zip(pair, CASES, strict=True):
            ev = episode(days, x)
            if ev["recovery"].startswith("至训练"):
                ev["recovery"] = "至验证末未恢复"
            ddrows.append(dict(strategy=k, mode=m, **ev))
    write(root / "drawdowns.csv", ddrows)
    alt = []
    for name, directory in [("late", late), ("early", early), ("last", last)]:
        d, v, sp, h = combine([directory])
        assert set(v) == set(load(lock / (name + ".json")))
        checks.update(h)
        for k in v:
            assert sp[k] == jobs[k]
            for j, mode in enumerate(CASES):
                if name == "last":
                    assert np.array_equal(v[k][j][: len(days) + 1], data[k][j])
                alt.append(
                    dict(
                        stage=name,
                        strategy=k,
                        start=d[0],
                        end=d[-1],
                        mode=mode,
                        **perf(v[k][j]),
                    )
                )
    write(root / "sensitivity.csv", alt)
    later = {(r["strategy"], r["mode"]): r for r in alt if r["stage"] == "late"}
    boundary = []
    for r in read(lock / "locked_2021.csv"):
        k, b = r["winner"], r["baseline"]
        if k:
            for mode in CASES:
                delta = later[k, mode]["sharpe"] - later[b, mode]["sharpe"]
                boundary.append(
                    dict(
                        **r,
                        mode=mode,
                        delta=delta,
                        **{x: later[k, mode][x] for x in ["sharpe", "dd", "cagr"]},
                    )
                )
    write(root / "boundary.csv", boundary)
    dump(root / "pins.json", checks)
    years = []
    selected = {k for x, y in contrasts for k in (x, y)}
    selected.update({p + "_" + k for p in ("CSI", "F300") for k in THREE})
    selected.add("F300_" + MAIN + "_n8")
    series = [
        r for r in read(REF / "live/curves.csv") if "2019-12-31" <= r["day"] <= days[-1]
    ]
    assert [r["day"] for r in series[1:]] == days
    etf = np.array([float(t["510500"]) for t in series])

    def byyear(k, mode, a):
        for year in range(2020, 2027):
            lo = bisect_left(days, str(year))
            hi = bisect_left(days, str(year + 1))
            years.append(
                dict(
                    strategy=k,
                    mode=mode,
                    year=year,
                    start=days[lo],
                    end=days[hi - 1],
                    **perf(a[lo : hi + 1]),
                )
            )

    for k in sorted(selected):
        for j, m in enumerate(CASES):
            byyear(k, m, data[k][j])
    byyear("510500", "ETF", etf)
    write(root / "years.csv", years)
    dump(root / "etf.json", perf(etf))
    print("verified", len(board), len(tests), len(contrasts), len(years))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
