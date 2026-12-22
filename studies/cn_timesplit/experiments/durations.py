"""Three fixed choices, equal validation dates for different lookback lengths."""

from pathlib import Path
import sys
from multiprocessing import get_context
import numpy as np
from .base import guard, load, write, dump, seal
from .walk import ALIASES, END, catalog, calendar, limits
from .run import ENV, one, perf, CASES
from .market import init
from .lock import pick, pair
from .forward import SCOPE, replay


def task(args):
    data, early, extra, days, jobs, window, year = args
    lo, hi = limits(days, year - window, year - 1)
    m = init(data, early, extra, lo, hi)
    ENV.update(m=m, jobs=jobs)
    scores = {}
    metrics = []
    for k in ALIASES:
        _, duo = one(k)
        records = [perf(duo[s][0]) for s in CASES]
        scores[k] = pair(records)
        metrics.extend(
            dict(year=year, start=lo, end=hi, window=window, k=k, mode=s, **r)
            for s, r in zip(CASES, records, strict=True)
        )
    return window, str(year), pick(scores, list(ALIASES))[0], metrics


def run(root, ref, data, early, extra, prior, train):
    guard(root, ref)
    days = calendar(early)
    jobs = catalog(prior)
    assert jobs == load(train / "grid.json")
    aliases = {k: jobs[k] for k in ALIASES}
    times = range(2018, 2027)
    plan = {
        "W5": {
            str(y): load(train / "locked.json")[str(y)]["chosen"]["center"]
            for y in times
        },
        "W3": {},
        "W7": {},
    }
    dump(root / "pins.json", {train.name: seal(train)})
    summary = []
    with get_context("fork").Pool(1, maxtasksperchild=1) as worker:
        for n, y, k, rows in worker.imap(
            task,
            [(data, early, extra, days, aliases, n, y) for y in times for n in [3, 7]],
        ):
            plan["W" + str(n)][y] = k
            summary.extend(rows)
            print(n, y, k)
    dump(root / "locked.json", plan)
    write(root / "training.csv", summary)
    m = init(data, early, extra, limits(days, 2018, 2026)[0], END)
    choices = {k: [(k, 1.0) for d in m.days] for k in ALIASES}
    for label, signals in plan.items():
        choices[label] = [(signals[d[:4]], 1.0) for d in m.days]
    SCOPE.update(m=m, choices=choices, jobs=jobs, stage="length", root=root)
    dump(root / "days.json", m.days)
    stats = []
    nav = {}
    for label in choices:
        rows, data = replay(label)
        stats += rows
        nav.update(data)
    assert m.p.validate_pairs(stats, choices) == {"length"}
    write(root / "stats.csv", stats)
    np.savez_compressed(root / "daily.npz", **nav)
    print("finished", len(stats), max(row["max_error"] for row in stats))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
