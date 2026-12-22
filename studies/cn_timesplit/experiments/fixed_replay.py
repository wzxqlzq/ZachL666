"""Replay the assigned accounts and only the days released by fixed-v1."""

import gc
import gzip
import json
import sys
import time
from contextlib import nullcontext
from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np

from studies.mining import workload
from .base import check, dump, guard, load, as_scalar, write, REF, ID, ROOT
from .market import init
from .fixed_setup import KEY, DATA
from .run import CASES, perf
from .fixed_checks import report

CASH = 10_000_000


def replay(m, job, x, mode, label, store):
    spec = job["policy"]
    b = m.Single(m, x, spec, m.pools[job["pool"]])
    w, n, stop = job["w"], job["n"], job["stop"]
    m.v.ready = m.ready[w]

    def levels(s, i):
        hi, lo, atr = m.level(s, i, w, n)
        # The engine sizes and sets the stop on twice its input unit.
        return hi, lo, atr * (stop / 2)

    m.v.levels = levels
    biggest = []

    def stream():
        for item in m.cal:
            yield item
            a = b.account
            mv = [a.marks[s] * pos.shares for s, pos in a.positions.items()]
            assert abs(sum(mv) - b.daily[-1]["mv"]) < 1e-5
            biggest.append(max(mv, default=0) / b.daily[-1]["nav"])

    b.run(stream())
    assert b.p["initial"] == CASH and not b.frozen and not x.hindsight
    chk = m.p.audit(m.v, b.daily, b.orders, m.schedule, initial=CASH)
    assert chk["max_error"] < 1e-5 and chk["fills"] == sum(
        o["qty"] > 0 for o in b.orders
    )
    nav = np.array([CASH] + [d["nav"] for d in b.daily])
    assert abs(sum(t["net"] for t in b.done) - (nav[-1] - CASH)) < 1e-4
    assert np.isfinite(nav).all() and min(nav) > 0 and len(nav) == len(m.days) + 1
    for o in b.orders:
        s = o["symbol"]
        i = m.v.ix[o["day"]]
        si = m.v.ix[o["signal"]]
        assert 120 <= si < i and o["reason"] != "add"
        if o["qty"]:
            assert o["price"] == m.v.px[s][i, 0]
            if o["side"] == "BUY":
                assert s in b.pool[i] and s in b.pool[si] and o["price"] <= o["limit"]
                hi, _, at = m.level(s, si, w, n)
                assert m.v.px[s][si, 3] > hi
                for j, e in sorted(m.v.events[s].items()):
                    if si < j <= i:
                        at *= float(e["multiplier"])
                assert abs(o["atr"] * 2 - at * stop) < 1e-7
                base = min(nav[i - 120], nav[si - 119])
                assert o["qty"] * o["limit"] <= base * spec["caps"][0] + 1e-4
                assert 2 * o["atr"] * o["qty"] <= base * spec["risks"][0] + 1e-4
    tape = json.dumps(
        b.orders, default=as_scalar, separators=(",", ":"), sort_keys=True
    ).encode()
    if store:
        with gzip.open(
            store / (label + "_" + mode + ".json.gz"), "xb", compresslevel=2
        ) as z:
            z.write(tape)
        if not store.name.startswith("train"):
            with gzip.open(
                store / (label + "_" + mode + "_daily.json.gz"),
                "xt",
                encoding="utf-8",
                compresslevel=2,
            ) as z:
                json.dump(b.daily, z, default=as_scalar)
    year = len(m.days) / 252
    return nav, dict(
        **perf(nav),
        fills=chk["fills"],
        orders=len(b.orders),
        unfilled=sum(o["qty"] == 0 for o in b.orders),
        partial=sum(0 < o["qty"] < o["submitted"] for o in b.orders),
        max_error=chk["max_error"],
        exposure=np.mean([d["mv"] / d["nav"] for d in b.daily]),
        max_weight=max(biggest),
        turnover=sum(o["amount"] / nav[m.v.ix[o["day"]] - 120] for o in b.orders)
        / (2 * year),
        fees=sum(
            o[k]
            for o in b.orders
            for k in ("stamp", "commission", "transfer", "slippage")
        ),
        actions=chk["actions"],
        conversions=len(b.conversions),
        approx=sum(
            e["source"] == "proxy" and i > 120 and s in b.daily[i - 121]["holdings"]
            for s, events in m.v.events.items()
            for i, e in events.items()
            if i >= 120
        ),
        order_hash=sha256(tape).hexdigest(),
        nav_hash=sha256(nav.tobytes()).hexdigest(),
    )


def segment(root, tag, days, jobs, records, curves, cost):
    m = init(Path(DATA), ROOT / "004", ROOT / "005", days[0], days[-1])
    from cnfreeze.ashare import book

    assert m.days == days and m.v.days[-1] == days[-1]
    assert set(m.p.executions("CN")) == set(CASES)
    assert all(len(m.pools["CSI_ref"][i]) <= 10 for i in range(120, len(m.v.days)))
    rows = {}
    store = root / tag
    store.mkdir()
    curves[tag] = {}
    for idx, (name, job) in enumerate(jobs.items(), 1):
        results = {}
        pair = []
        for stressed in [False, True] if cost else [False]:
            t = tag + "_cost" if stressed else tag
            ctx = (
                patch.object(
                    book, "costs", partial(book.costs, commission=0.001, minimum=10.0)
                )
                if stressed
                else nullcontext()
            )
            with ctx:
                for mode, x in m.p.executions("CN").items():
                    if stressed:
                        x = replace(x, slip=0.001)
                    nav, stats = replay(
                        m, job, x, mode, name, store if not stressed else None
                    )
                    records.append(
                        dict(
                            segment=t,
                            k=name,
                            mode=mode,
                            start=days[0],
                            end=days[-1],
                            **stats,
                        )
                    )
                    if not stressed:
                        pair.append(nav)
                        results[mode] = dict(nav=nav[1:].tolist(), fills=stats["fills"])
        rows[name] = results
        curves[tag][name] = tuple(pair)
        if idx % 10 == 0 or idx == len(jobs):
            print(tag, idx, len(jobs), time.strftime("%H:%M:%S"), flush=True)
    del m
    return dict(
        as_of=days[-1],
        dates=days,
        accounts={k: v for k, v in rows.items() if k not in ("B", "C")},
    )


def run(root, ref):
    guard(root, ref)
    assert load(root / "scope.json")["round"] == KEY
    w = workload(ID, root.name)
    assert tuple(w["execution"]) == CASES and w["capital"] == CASH
    for k, h in load(REF / "fixedcalendar/fixed_sources.json").items():
        if k in ("004", "005"):
            check(ROOT / k, h)
    jobs = dict(w["accounts"])
    base = jobs.pop("baseline")
    jobs.update(baseline=base["A"], B=base["B"], C=base["C"])
    stages = dict(w["dates"])
    if w["stage"] == "test":
        stages["early"] = [
            d
            for d in load(REF / "fixedcalendar/fixed_dates.json")
            if "2010-07-05" <= d <= stages["test"][-1]
        ]
    records = []
    paths = {}
    evidence = dict(scope_sha256=w["scope_sha256"], segments={})
    for tag, days in stages.items():
        print("begin", tag, len(days), len(jobs), flush=True)
        out = segment(root, tag, days, jobs, records, paths, tag in ("train", "test"))
        if tag != "early":
            evidence["segments"][tag] = out
        gc.collect()
    write(root / "accounts.csv", records)
    np.savez_compressed(
        root / "curves.npz",
        **{f"{s}_{k}": np.array(v) for s, u in paths.items() for k, v in u.items()},
    )
    report(root, jobs, records, paths, stages, evidence, w)
    dump(root / "evidence.json", evidence)
    print("audit", len(records), max(r["max_error"] for r in records), flush=True)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
