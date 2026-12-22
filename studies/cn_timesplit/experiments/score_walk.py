"""Metrics for outer-year replays, costs, repeated window and parameter sensitivity."""

from pathlib import Path
from bisect import bisect_left
import sys
import numpy as np
from .base import guard, load, write, dump, read, seal, REF
from .walk import YEARS, ALIASES, choose
from .run import CASES, perf
from .evaluate import correlation, paired
from .forward import ROLL, GATES
from .diagnose import episode
from .regimes import stats

CENTERS = [*ALIASES, *ROLL]
COMPARE = ["A", "B", "C", "center", "local"]


def metrics(directory):
    tab = read(directory / "stats.csv")
    days = load(directory / "days.json")
    names = list(dict.fromkeys(r["strategy"] for r in tab))
    assert len(names) * 2 == len(tab)
    curves = {}
    with np.load(directory / "daily.npz") as npz:
        for k in names:
            curves[k] = [npz[k + "@" + m] for m in CASES]
    for r in tab:
        nav = curves[r["strategy"]][CASES.index(r["case"])]
        assert len(nav) == len(days) + 1 and nav[0] == 1e7
        assert all(abs(float(r[x]) - v) < 1e-12 for x, v in perf(nav).items())
    return days, curves


def table(a, days, start, end):
    i, j = bisect_left(days, str(start)), bisect_left(days, str(end + 1))
    assert j > i
    return {
        (k, m): perf(x[i : j + 1]) for k in a for x, m in zip(a[k], CASES, strict=True)
    }


def aggregate(t, k, what="sharpe"):
    return (max if what == "dd" else min)(float(t[k, m][what]) for m in CASES)


def monthly(root, days, nav):
    rows = []
    for i, d in enumerate(days, 1):
        if i == len(days) or d[:7] != days[i][:7]:
            r = dict(day=d)
            for m, j in zip(CASES, range(2), strict=True):
                for k in [*COMPARE, "A__bad"]:
                    x = nav[k][j]
                    r[k + "_" + m] = x[i] / x[0]
                    r[k + "_" + m + "_dd"] = x[i] / max(x[: i + 1]) - 1
            rows.append(r)
    write(root / "monthly.csv", rows)


def yearly(root, days, nav, train, cold):
    grid = load(train / "grid.json")
    locked = load(train / "locked.json")
    ind = {(int(x["year"]), x["k"], x["mode"]): x for x in read(cold / "annual.csv")}
    ann = []
    shifts = []
    actual = []
    separate = []
    for y in YEARS:
        f = locked[str(y)]
        assert f["chosen"] == choose(f["scores"])[0]
        diag = table(nav, days, y, y)
        for (k, m), p in diag.items():
            ann.append(dict(year=y, k=k, mode=m, **p))
        c = {(k, m): ind[y, k, m] for k in grid for m in CASES}
        picks = f["chosen"]
        row = dict(year=y, start=f["first"], end=f["last"], **picks)
        for k in ALIASES:
            row[k + "_ok"] = f["groups"][k]["passed"]
            row[k + "_train"] = f["scores"][k]["score"]
            row[k + "_train_dd"] = f["scores"][k]["worst"]
        for k in CENTERS:
            row[k + "_test"] = aggregate(diag, k)
            row[k + "_return"] = aggregate(diag, k, "total")
            chosen = picks.get(k, k)
            if chosen:
                for m in CASES:
                    q = c[chosen, m]
                    separate.append(
                        dict(
                            year=y,
                            k=k,
                            chosen=chosen,
                            mode=m,
                            **{
                                a: float(q[a]) for a in ("total", "dd", "sharpe", "vol")
                            },
                        )
                    )
            row[k + "_cold"] = aggregate(c, chosen) if chosen else 0.0
        actual.append(row)
        for family in ("all", *ALIASES):
            keys = [k for k in grid if family == "all" or k.startswith(family)]
            fit = [f["scores"][k]["score"] for k in keys]
            validation = [aggregate(c, k) for k in keys]
            key = picks["local"] if family == "all" else family
            shifts.append(
                dict(
                    year=y,
                    family=family,
                    chosen=key,
                    eligible=sum(f["scores"][k]["worst"] <= 0.30 for k in keys),
                    rank_corr=correlation(fit, validation),
                    train=fit[keys.index(key)] if key else None,
                    test=aggregate(c, key) if key else None,
                    rank=1 + sum(n > aggregate(c, key) + 1e-12 for n in validation)
                    if key
                    else None,
                    median=np.median(validation),
                    low=min(validation),
                    high=max(validation),
                )
            )
    write(root / "annual.csv", ann)
    write(root / "folds.csv", actual)
    write(root / "standalone.csv", separate)
    write(root / "ranks.csv", shifts)
    print(
        "annual",
        [
            (
                r["year"],
                r["center"],
                r["local"],
                round(r["A_test"], 2),
                round(r["local_test"], 2),
            )
            for r in actual
        ],
    )


def depth(x, days):
    d = episode(days, x)
    if d["recovery"].startswith("至"):
        d["recovery"] = "未恢复"
    return d


def risk(root, nav, days, weather):
    rows = read(weather / "conditions.csv")
    data = load(weather / "index.json")
    audit = stats(
        data["days"],
        np.array(data["close"]),
        np.array(data["counts"]),
        np.array(data["above"]),
    )
    assert len(days) == len(rows) == len(audit)
    assert all(
        d == r["day"] and all(str(v) == r[k] for k, v in z.items())
        for r, d, z in zip(rows, days, audit, strict=True)
    )
    results = []
    for signal in ("bad", "trend", "breadth", "vol"):
        fired = np.array([int(r[signal]) for r in rows])
        for k in COMPARE:
            for m, x in zip(CASES, nav[k], strict=True):
                rets = x[20:] / x[:-20] - 1
                for value in (0, 1):
                    mask = fired[: len(rets)] == value
                    valid = rets[mask]
                    results.append(
                        dict(
                            signal=signal,
                            strategy=k,
                            mode=m,
                            flag=value,
                            count=len(valid),
                            loss=np.mean(valid < 0),
                            tail=np.mean(valid < -0.05),
                            mean=valid.mean(),
                            q10=np.quantile(valid, 0.1),
                        )
                    )
    write(root / "regime.csv", results)


def tests(root, nav, days, live):
    pairs = [
        ("B", "A"),
        ("C", "A"),
        ("center", "A"),
        ("center", "B"),
        ("center", "C"),
        ("local", "center"),
        ("local", "A"),
    ]
    pairs.extend([(k + "__" + g, k) for k in COMPARE for g in GATES])
    pairs.extend((k + "__bad", k + "__half") for k in COMPARE)
    pairs.extend((k, k[0]) for k in nav if "_" in k and "__" not in k)
    ci = paired(nav, pairs)
    yy = np.array([int(d[:4]) for d in days])
    roll = []
    remove = []
    for k in nav:
        if k not in [*COMPARE, "A__bad", "A__half", "A__pause"]:
            continue
        for m, v in zip(CASES, nav[k], strict=True):
            r = np.diff(v) / v[:-1]
            for y in YEARS:
                u = r[yy != y]
                remove.append(
                    dict(
                        k=k,
                        mode=m,
                        omitted=y,
                        sharpe=np.sqrt(252) * u.mean() / u.std(ddof=1),
                    )
                )
            win = np.lib.stride_tricks.sliding_window_view(r, 252)
            sr = np.sqrt(252) * win.mean(1) / win.std(1, ddof=1)
            growth = v[252:] / v[:-252] - 1
            roll.append(
                dict(
                    k=k,
                    mode=m,
                    n=len(win),
                    positive=np.mean(growth > 0),
                    median=np.median(growth),
                    worst=min(growth),
                    median_s=np.median(sr),
                    min_s=min(sr),
                    positive_yr=sum(
                        v[1:][yy == y][-1] > v[:-1][yy == y][0]
                        for y in range(2016, 2026)
                    ),
                )
            )
    write(root / "rolling.csv", roll)
    write(root / "omit.csv", remove)
    write(
        root / "comparisons.csv",
        [
            dict(
                k=k,
                base=b,
                mode=m,
                **vals,
                ret=live[k, m]["cagr"] - live[b, m]["cagr"],
                dd=live[k, m]["dd"] - live[b, m]["dd"],
            )
            for (k, b, m), vals in ci.items()
        ],
    )
    print("contrasts", len(ci))
    return ci


def run(
    root, ref, train, weather, repro, main, cold, cost, durations, restart, whole, early
):
    guard(root, ref)
    folders = (
        train,
        weather,
        repro,
        main,
        cold,
        cost,
        durations,
        restart,
        whole,
        early,
    )
    pins = {f.name: seal(f) for f in folders}
    dump(root / "pins.json", pins)
    for f in folders[2:]:
        src = load(f / "pins.json")
        assert src[train.name] == pins[train.name] and all(
            pins[k] == h for k, h in src.items()
        )
    days, nav = metrics(main)
    assert len(days) == 2608 and len(nav) == 66
    for g in ["", *["__" + k for k in GATES]]:
        for v, t in zip(nav["center" + g], nav["median" + g], strict=True):
            assert np.array_equal(v, t)
    for k in ["A_cap_lo", "A_cap_hi"]:
        assert all(np.array_equal(v, t) for v, t in zip(nav[k], nav["A"], strict=True))
    live = table(nav, days, 2016, 2026)
    risk(root, nav, days, weather)
    monthly(root, days, nav)
    yearly(root, days, nav, train, cold)
    tests(root, nav, days, live)
    statsrows = []
    for lab, z in [
        ("live", main),
        ("cost", cost),
        ("restart", restart),
        ("history", whole),
        ("early", early),
        ("length", durations),
    ]:
        d, a = metrics(z)
        for r in read(z / "stats.csv"):
            k, m = r["strategy"], r["case"]
            x = a[k][CASES.index(m)]
            statsrows.append(
                dict(
                    stage=lab,
                    start=d[0],
                    end=d[-1],
                    k=k,
                    mode=m,
                    **perf(x),
                    **depth(x, d),
                    exposure=float(r["exposure"]),
                    fills=int(r["fills"]),
                    fees=float(r["fees"]),
                )
            )
    write(root / "results.csv", statsrows)
    windows = []
    for left, right in [(2016, 2020), (2021, 2026), (2016, 2025), (2016, 2026)]:
        t = table(nav, days, left, right)
        for (k, m), r in t.items():
            windows.append(dict(start=left, end=right, k=k, mode=m, **r))
    write(root / "segments.csv", windows)
    grid = load(train / "grid.json")
    summary = []
    for k, j in grid.items():
        p = j["policy"]
        row = dict(
            k=k, risk=p["risks"][0], cap=p["caps"][0], stop=j["stop"], trail=p["trail"]
        )
        for stage in ("live", "history", "early"):
            t = {(i["k"], i["mode"]): i for i in statsrows if i["stage"] == stage}
            for field in ("sharpe", "dd", "cagr"):
                row[stage + "_" + field] = aggregate(t, k, field)
        summary.append(row)
    write(root / "nearby.csv", summary)
    # Earliest frozen 510500 level is 2017-01-03. Match the starting close.
    bench = [r for r in read(REF / "live/curves.csv") if r["day"] <= days[-1]]
    ix = days.index(bench[0]["day"])
    assert days[ix:] == [r["day"] for r in bench]
    etf = np.array([float(r["510500"]) for r in bench])
    result = [dict(k="510500", mode="ETF", start=days[ix], end=days[-1], **perf(etf))]
    for k in COMPARE:
        for m, v in zip(CASES, nav[k], strict=True):
            result.append(
                dict(k=k, mode=m, start=days[ix], end=days[-1], **perf(v[ix + 1 :]))
            )
    write(root / "benchmark.csv", result)
    print("finished", len(statsrows), len(summary), len(result))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
