"""Examine the drawdown constraint over unbroken long paths, including the original early stress."""

from pathlib import Path
from multiprocessing import get_context
from .base import check, load, write, dump, seal, ROOT, guard
from .forward import SCOPE, replay
from .market import init
from .walk import END, ALIASES, catalog
from .run import CASES
import sys
import gc
import numpy as np


def run(root, ref, data, early, extra, prior, train, begin):
    guard(root, ref)
    jobs = catalog(prior)
    assert jobs == load(train / "grid.json")
    assert begin in ("2010-11-08", "2010-07-05")
    dump(root / "pins.json", {train.name: seal(train)})
    m = init(data, early, extra, begin, END)
    assert m.days[-1] == END
    dump(root / "days.json", m.days)
    choices = {k: [(k, 1.0)] * len(m.days) for k in jobs}
    SCOPE.update(m=m, choices=choices, jobs=jobs, stage="history", root=root)
    gc.collect()
    gc.freeze()
    stats = []
    nav = {}
    with get_context("fork").Pool(2) as pool:
        for i, (rows, pair) in enumerate(pool.imap(replay, jobs)):
            stats += rows
            nav.update(pair)
            if i % 5 == 0:
                print(i, rows[0]["strategy"])
    assert m.p.validate_pairs(stats, list(choices)) == {"history"}
    pins = load(prior / "pins.json")
    for k, key in ALIASES.items():
        if begin == "2010-07-05" and k == "C":
            continue
        runid = (
            {"A": "008", "B": "010", "C": "020"}[k] if begin == "2010-11-08" else "016"
        )
        z = check(ROOT / runid, pins[runid])
        d = load(z / "days.json")
        assert m.days[: len(d)] == d
        with np.load(z / "curves.npz") as old:
            for mode in CASES:
                x = old[load(z / "alias.json")[key] + "__" + mode]
                y = nav[k + "@" + mode][: len(x)]
                assert np.array_equal(x, y), (k, mode, max(abs(x - y)))
    write(root / "stats.csv", stats)
    np.savez_compressed(root / "daily.npz", **nav)
    print("history verified", len(stats), max(r["max_error"] for r in stats))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:-1]), sys.argv[-1])
