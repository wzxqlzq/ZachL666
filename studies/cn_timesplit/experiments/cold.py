"""Sensitivity only. Start each annual comparison independently and keep durations distinct."""

from pathlib import Path
from .walk import YEARS, catalog, calendar, limits, choose
from .run import ENV, one, perf, CASES
from .base import guard, load, write, dump, seal
from .market import init
from multiprocessing import get_context
import sys
import time
import gc


def annual(args):
    data, early, extra, year, days, jobs = args
    start, end = limits(days, year, year)
    m = init(data, early, extra, start, end)
    ENV.update(m=m, jobs=jobs)
    rows = []
    for k in jobs:
        _, pair = one(k)
        for mode in CASES:
            nav, detail = pair[mode]
            rows.append(
                dict(
                    year=year,
                    start=start,
                    end=end,
                    days=len(nav) - 1,
                    k=k,
                    mode=mode,
                    **perf(nav),
                    **detail,
                )
            )
    ENV.clear()
    return year, rows


def run(root, ref, data, early, extra, prior, train):
    guard(root, ref)
    jobs = catalog(prior)
    assert jobs == load(train / "grid.json")
    locked = load(train / "locked.json")
    for f in locked.values():
        assert choose(f["scores"])[0] == f["chosen"]
    dump(root / "pins.json", {train.name: seal(train)})
    days = calendar(early)
    allrows = []
    gc.collect()
    gc.freeze()
    t = time.monotonic()
    with get_context("fork").Pool(1, maxtasksperchild=1) as w:
        for y, rows in w.imap(
            annual, [(data, early, extra, y, days, jobs) for y in YEARS]
        ):
            print(y, len(rows), round(time.monotonic() - t, 1))
            write(root / f"year_{y}.csv", rows)
            allrows.extend(rows)
    write(root / "annual.csv", allrows)
    print("verified", len(allrows), max(r["max_error"] for r in allrows))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
