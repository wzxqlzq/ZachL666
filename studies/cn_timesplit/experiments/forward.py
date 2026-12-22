"""Replay continuous, funded, long-only accounts. Reconfigure at year boundaries."""

import gc
import gzip
import json
import sys
import time
from functools import partial
from pathlib import Path
from multiprocessing import get_context
from dataclasses import replace
from unittest.mock import patch
from contextlib import nullcontext
import numpy as np
from .base import ROOT, guard, check, load, read, write, dump, seal, as_scalar
from .walk import ALIASES, calendar, limits, catalog, YEARS, choose, END
from .run import CASES, perf
from .market import init

SCOPE = {}
ROLL = ("center", "local", "median")
GATES = ("bad", "trend", "vol", "breadth", "half", "pause")


def scenarios(jobs, stage):
    choices = list(jobs) if stage == "live" else list(ALIASES)
    rules = list(ROLL)
    if stage != "repro":
        choices += rules
        choices += [
            a + "__" + gate
            for a in [*ALIASES, *rules]
            for gate in (GATES if stage == "live" else ("bad",))
        ]
    return choices


def risk_multiplier(gate, row):
    if gate == "normal":
        return 1.0
    if gate == "half":
        return 0.5
    if gate == "pause":
        return 0.0 if row["bad"] else 1.0
    return 0.5 if row[gate] else 1.0


def path(name, lock, flags, days):
    core, _, gate = name.partition("__")
    return [
        (
            lock[d[:4]]["chosen"][core] if core in ROLL else core,
            risk_multiplier(gate or "normal", flags[d]),
        )
        for d in days
    ]


def stream(m, b, choices, jobs):
    current = ""
    v = m.v
    v.ready = m.ready[55]
    for o, (choice, f) in zip(m.cal, choices, strict=True):
        if choice and choice != current:
            b.buys.clear()
            current = choice
            job = jobs[choice]
            b.pool = m.pools[job["pool"]]
            p = job["policy"]
            half = dict(p, caps=[p["caps"][0] * 0.5], risks=[p["risks"][0] * 0.5])

            def levels(s, i, scale=job["stop"] / 2):
                high, low, n = m.level(s, i, 55, 20)
                return high, low, n * scale

            v.levels = levels
        if not current:
            v.levels = lambda s, i: m.level(s, i, 55, 20)
            b.pool = [frozenset()] * len(v.days)
        else:
            b.p = half if f == 0.5 else p
        if not choice or f == 0:
            b.buys.clear()
        yield o


def replay(name):
    m, choices, jobs, stage, root = [
        SCOPE[k] for k in ("m", "choices", "jobs", "stage", "root")
    ]
    from cnfreeze.ashare import book

    start = (
        jobs[name.partition("__")[0]] if name.partition("__")[0] in jobs else jobs["A"]
    )
    schedule = choices[name]
    costs = (
        patch.object(book, "costs", partial(book.costs, commission=0.001, minimum=10.0))
        if stage == "cost"
        else nullcontext()
    )
    stats = []
    curves = {}
    with costs:
        for mode, x in m.p.executions("CN").items():
            if stage == "cost":
                x = replace(x, slip=0.001)
            b = m.Single(m, x, start["policy"], m.pools[start["pool"]])
            b.run(stream(m, b, schedule, jobs))
            initial = b.p["initial"]
            assert initial == 1e7 and not b.frozen
            chk = m.p.audit(m.v, b.daily, b.orders, m.schedule, initial=initial)
            assert chk["max_error"] < 1e-5
            nav = np.array([initial] + [d["nav"] for d in b.daily])
            assert (
                len(nav) == len(m.days) + 1
                and abs(sum(x["net"] for x in b.done) - (nav[-1] - initial)) < 1e-4
            )
            assert all(
                x["signal"] < x["day"]
                and (
                    not x["qty"]
                    or x["price"] == m.v.px[x["symbol"]][m.v.ix[x["day"]], 0]
                )
                for x in b.orders
            )
            for x in b.orders:
                if x["side"] == "BUY" and x["qty"]:
                    k, f = schedule[m.v.ix[x["day"]] - 120]
                    assert k and f > 0
                    p = jobs[k]["policy"]
                    basis = b.daily[m.v.ix[x["day"]] - 121]["nav"]
                    assert x["qty"] * x["limit"] <= basis * f * p["caps"][0] + 1e-5
                    assert 2 * x["atr"] * x["qty"] <= basis * f * p["risks"][0] + 1e-5
            exp = np.array([d["mv"] / d["nav"] for d in b.daily])
            assert np.isfinite(nav).all() and min(nav) > 0
            code = name + "@" + mode
            curves[code] = nav
            curves[code + "@exp"] = exp
            if stage == "live" and (
                name in ALIASES or name in ROLL or name.endswith("__bad")
            ):
                with gzip.open(
                    root / "orders" / f"{code}.json.gz",
                    "xt",
                    encoding="utf-8",
                    compresslevel=3,
                ) as out:
                    json.dump(b.orders, out, default=as_scalar, ensure_ascii=False)
            stats.append(
                dict(
                    strategy=name,
                    case=mode,
                    variant=stage,
                    **perf(nav),
                    fills=chk["fills"],
                    actions=chk["actions"],
                    max_error=chk["max_error"],
                    exposure=exp.mean(),
                    turnover=sum(x["amount"] for x in b.orders) / initial,
                    fees=sum(
                        x[f]
                        for x in b.orders
                        for f in ("commission", "stamp", "transfer", "slippage")
                    ),
                )
            )
    return stats, curves


def run(root, ref, data, early, extra, prior, train, weather, stage):
    guard(root, ref)
    jobs = catalog(prior)
    assert load(train / "grid.json") == jobs
    locks = load(train / "locked.json")
    assert len(locks) == len(YEARS)
    for y in YEARS:
        fold = locks[str(y)]
        assert fold["last"] < str(y) and fold["first"][:4] == str(y - 5)
        assert choose(fold["scores"])[0] == fold["chosen"]
    flags = {
        r["day"]: {k: int(r[k]) for k in ("bad", "vol", "breadth", "trend")}
        for r in read(weather / "conditions.csv")
        if r["asof"] < r["day"]
    }
    pins = {f.name: seal(f) for f in (train, weather)}
    assert stage in ("live", "cost", "repro", "restart")
    start = limits(calendar(early), 2016 if stage in ("live", "cost") else 2020, 2026)[
        0
    ]
    m = init(data, early, extra, start, END)
    assert all(
        m.v.days[i + 119] == r["asof"]
        for i, r in enumerate(
            r for r in read(weather / "conditions.csv") if r["day"] >= start
        )
    )
    (root / "orders").mkdir()
    names = scenarios(jobs, stage)
    choices = {k: path(k, locks, flags, m.days) for k in names}
    dump(root / "pins.json", pins)
    dump(root / "days.json", m.days)
    dump(root / "names.json", names)
    SCOPE.update(m=m, choices=choices, jobs=jobs, stage=stage, root=root)
    gc.collect()
    gc.freeze()
    ts = time.monotonic()
    summary = []
    curves = {}
    with get_context("fork").Pool(2) as w:
        for i, (st, nav) in enumerate(w.imap(replay, names)):
            summary += st
            curves.update(nav)
            if i % 5 == 0:
                print(stage, i, names[i], round(time.monotonic() - ts, 1))
    assert m.p.validate_pairs(summary, names) == {stage}
    if stage in ("repro", "restart"):
        pins0 = load(prior / "pins.json")
        for k, source in ALIASES.items():
            batch = "022" if k == "C" else "013"
            d = check(ROOT / batch, pins0[batch])
            assert m.days == load(d / "days.json")
            with np.load(d / "curves.npz") as archive:
                for mode in CASES:
                    a = curves[k + "@" + mode]
                    b = archive[load(d / "alias.json")[source] + "__" + mode]
                    assert np.array_equal(a, b), (k, mode, abs(a - b).max())
        print("all six frozen trajectories identical")
    write(root / "stats.csv", summary)
    np.savez_compressed(root / "daily.npz", **curves)
    print("finished", stage, len(summary), max(r["max_error"] for r in summary))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:-1]), sys.argv[-1])
