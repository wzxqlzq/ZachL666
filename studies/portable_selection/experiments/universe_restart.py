"""Independent cash starts. Reuse the same recurrences, warm-up data and execution pair."""

import sys
from pathlib import Path
from bisect import bisect_right
import numpy as np
from .screen_replay import run, form
from .cn_analysis import metrics, MODES
from .common import read, load, write

CANDIDATES = ("CSI", "F250", "F300", "F350")
YEARS = range(2017, 2026)


def cold(days, live, rows, arms):
    full = form(days, live, rows, arms)
    starts = {
        y: min(x["week"] for x in rows if x["week"].startswith(str(y))) for y in YEARS
    }
    return {
        str(y) + "_" + key: [
            s if d >= starts[y] else frozenset()
            for s, d in zip(full["L_" + key], days, strict=True)
        ]
        for y in YEARS
        for key in CANDIDATES
    }


def main(root, src, ref, data, act, rank, rawroot, prev):
    run(root, src, ref, data, act, rank, rawroot, prev, plan=cold, delay=False)
    days = load(root / "meta.json")["days"]
    weeks = sorted({x["week"] for x in read(rank / "choices.csv")})
    stats = []
    with np.load(root / "nav.npz") as nav:
        for y in YEARS:
            i = days.index(min(d for d in weeks if d.startswith(str(y))))
            for key in CANDIDATES:
                for m in MODES:
                    series = nav[f"base__{y}_{key}__{m}"]
                    assert np.all(series[: i + 1] == 1e7)
                    for kind, n in [
                        ("all", len(days)),
                        ("three", bisect_right(days, str(y + 2) + "-12-31")),
                    ]:
                        if kind == "three" and y > 2023:
                            continue
                        p = metrics(series[i : n + 1])
                        stats.append(
                            dict(
                                arm=key,
                                case=m,
                                period=kind,
                                year=y,
                                start=days[i],
                                end=days[n - 1],
                                **p,
                            )
                        )
    write(root / "restarts.csv", stats)
    for k in CANDIDATES:
        a = [r for r in stats if r["period"] == "all" and r["arm"] == k]
        print(k, max(t["mdd"] for t in a), min(t["sharpe"] for t in a))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
