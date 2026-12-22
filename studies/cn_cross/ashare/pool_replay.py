"""Run one unchanged pair for each schedule, then reconcile cash, signals and NAV."""

import csv
import gc
import sys
from argparse import ArgumentParser
from datetime import date
from itertools import groupby
from math import fsum
from multiprocessing import get_context
from pathlib import Path
from functools import lru_cache
from unittest.mock import patch
from . import rules
import numpy as np
from studies.cn_cross.experiments.drawdown import INITIAL, write
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.strategies.adaptive_signal import Signals
from studies.cn_cross.validation.refill import Inputs
from vnpy_research.data.actions import load_actions
from .pool_inputs import PIN62
from .pool_rights import RightsBook, audit
from .paired import (
    ROOT,
    KEYS,
    prepare,
    policy,
    executions,
    compare_old,
    validate_pairs,
    write_json,
    REFS,
)
from .book import CalendarTerms
from .replay import stats, tape
from .neighbours import terminal_schedule
from .multi import getbench, metrics, exposure_metrics
from .selection_check import _breakout

ENV = {}
_board = rules._board


def pool_board(symbol):
    # SZSE notice 2025-028. Same ChiNext issuer, renamed on 2025-02-17.
    # Fixed PIT membership begins only in June 2025.
    return _board("300114.SZSE" if symbol == "302132.SZSE" else symbol)
KEY = KEYS[0]
PIN = "13cf1399b8b946b35e6e944c32c27148426f1f1bb1ed7cfcedb8573d35e6339b"


class Quotes:
    def __init__(self, px, i):
        self.px = px
        self.i = i

    def __contains__(self, s):
        return self.px[s][self.i, 4] > 0

    def __getitem__(self, s):
        b = self.px[s][self.i]
        assert b[4] > 0
        return float(b[0]), float(b[1]), float(b[3])


class Compact:
    """Store one computed result per symbol/day, in float64 like the input."""

    def __init__(self, v, size, calc):
        self.data = {s: np.full((len(v.days), size), np.nan) for s in v.px}
        self.calc = calc

    def __call__(self, s, i):
        r = self.data[s][i]
        if r[0] != r[0]:
            r[:] = self.calc(s, i)
        return tuple(map(float, r))


class PoolBook(RightsBook):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cancelled = []

    def buys_before_open(self, day, marks, quotes=None):
        for s, (sig, *_) in self.buys.items():
            if s not in self.pool[self.i]:
                self.cancelled.append((s, sig, day))
        return super().buys_before_open(day, marks, quotes)


def init(a):
    assert seal(a.pool)[0] == PIN and seal(ROOT / "062")[0] == PIN62
    h, old, cal, _, previous = prepare(a, multi=True)
    v = Inputs(a.pool, a.data)
    assert v.days == old.days and len(v.px) == 636
    for s in v.px:
        assert rules._board(s) in ("main", "star", "chinext")
    v.px = {s: np.asarray(b) for s, b in v.px.items()}
    v.ready = {s: np.cumsum(b[:, 4] > 0) > 55 for s, b in v.px.items()}
    v.levels = Compact(v, 3, v.levels.__wrapped__)
    signal = Compact(v, 2, Signals(v)._compute)
    h.actions = load_actions(
        a.data, set(v.px), date.fromisoformat(v.days[0]), max(h.sessions)
    )
    schedule = terminal_schedule(a, h)
    calendar = [(i, d, dt, stamp, Quotes(v.px, i)) for i, d, dt, stamp, _q in cal]
    refs = np.load(a.pool / "reference.npy", mmap_mode="r")
    prices = CalendarTerms(v, {s: np.asarray(refs[j]) for j, s in enumerate(v.px)})
    prices.get = lru_cache(30000)(prices._get)
    for s, old_ref in previous.reference.items():
        assert np.array_equal(prices.reference[s], old_ref, equal_nan=True), s
    days = list(v.days[120:])
    total, price = getbench(days)
    ENV.update(
        h=h,
        v=v,
        calendar=calendar,
        signal=signal,
        prices=prices,
        schedule=schedule,
        days=days,
        total=total,
        price=price,
        args=a,
    )
    (a.root / "orders").mkdir()
    write_json(
        a.root / "experiment.json",
        dict(
            argv=sys.argv,
            inputs=PIN,
            main=PIN62,
            market=a.market,
            primary=KEY,
            policy=policy(KEY),
            days=days,
            old_prices=len(previous.reference),
            price_count=len(prices.reference),
        ),
    )
    print(
        "references and initial prices verified",
        len(previous.reference),
        len(prices.reference),
    )


def plans(root):
    with (root / "schedules.csv").open() as f:
        for (kind, trial), rows in groupby(
            csv.DictReader(f), key=lambda x: (x["group"], int(x["trial"]))
        ):
            yield kind, trial, {x["effective"]: x["symbols"] for x in rows}


def stages(v, changes):
    active = frozenset()
    pool = []
    for d in v.days:
        if d in changes:
            active = frozenset(sys.intern(x) for x in changes[d].split(",") if x)
        pool.append(active)
    assert not any(pool[:120]) and all(0 < len(b) <= 10 for b in pool[120:])
    return pool


def pair(spec):
    kind, trial, changes = spec
    name = f"{kind}_{trial:03}"
    e = ENV
    v = e["v"]
    args = e["args"]
    pool = stages(v, changes)
    if not trial:
        assert pool == v.pools[REFS["B"]]
    out = []
    for m, engine in executions(args.market).items():
        b = PoolBook(
            e["h"],
            v,
            policy(KEY),
            pool,
            e["signal"],
            e["prices"],
            engine,
            schedule=e["schedule"],
        ).run(e["calendar"])
        assert not b.frozen
        nav = np.array([INITIAL] + [r["nav"] for r in b.daily])
        if not trial:
            print("control", compare_old(args.archive, KEY, m, b))
            with np.load(ROOT / "062/curves.npz") as old:
                assert np.array_equal(nav[1:], old[KEY + "__" + m + "__main"])
        check = audit(v, b.daily, b.orders, e["schedule"])
        assert check["days"] == len(nav) - 1
        assert abs(fsum(t["net"] for t in b.done) - (nav[-1] - INITIAL)) < 1e-5
        orders = [x for x in b.orders if x["side"] == "BUY"]
        for x in orders:
            _breakout(v, pool, x)
        for s, sig, d in b.cancelled:
            assert s in pool[v.ix[sig]] and s not in pool[v.ix[d]]
        row = stats(KEY, m, b)
        assert row["buys"] == len(b.done) and row["fills"] == check["fills"]
        row.update(metrics(nav, e["days"], e["total"], e["price"]))
        row.update(exposure_metrics.summarize(b, e["total"], e["days"]))
        profits = [t["net"] for t in b.done if t["exit"]]
        losses = -fsum(min(0, p) for p in profits)
        row.update(
            group=kind,
            trial=trial,
            variant=name,
            cancelled=len(b.cancelled),
            signals=len(
                {(x["symbol"], x["signal"]) for x in orders}
                | {(s, sig) for s, sig, _day in b.cancelled}
            ),
            checked=len(orders),
            names=len({t["symbol"] for t in b.done}),
            conversions=len(b.conversions),
            closed_trades=len(profits),
            win_rate=sum(p > 0 for p in profits) / len(profits),
            pf=fsum(max(0, p) for p in profits) / losses if losses else None,
            **check,
        )
        tape(args.root / "orders" / f"{name}__{m}.csv.gz", b.orders)
        out.append((row, nav))
    return out


def main(a):
    init(a)
    items = plans(a.pool)
    rows = []
    curves = {}

    def save(pair_data):
        for row, nav in pair_data:
            rows.append(row)
            curves[row["variant"] + "__" + row["case"]] = nav
        if len(rows) % 20 == 2:
            print("paired accounts complete", len(rows), flush=True)

    save(pair(next(items)))
    gc.collect()
    gc.freeze()
    with get_context("fork").Pool(2) as workers:
        for result in workers.imap_unordered(pair, items, chunksize=1):
            save(result)
    rows.sort(key=lambda x: (x["trial"], x["group"], x["case"]))
    assert len(rows) == len(curves) == 402
    assert validate_pairs(rows, keys=(KEY,)) == {"original_000"} | {
        f"{g}_{i:03}" for g in ("weekly", "matched") for i in range(1, 101)
    }
    write(a.root / "accounts.csv", rows)
    np.savez_compressed(a.root / "nav.npz", **curves)
    print(
        "verified",
        len(rows),
        sum(r["checked"] for r in rows),
        max(r["max_error"] for r in rows),
    )


def cli():
    p = ArgumentParser()
    p.add_argument("--market", choices=["CN"], required=True)
    for name in ("root", "data", "db", "sources", "archive", "pool"):
        p.add_argument("--" + name, required=True, type=Path)
    return p.parse_args()


if __name__ == "__main__":
    with patch.object(rules, "_board", pool_board):
        main(cli())
