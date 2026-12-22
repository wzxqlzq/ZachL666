"""Cross-check common cases of two code versions and sensitivity to the training endpoint."""

from pathlib import Path
from bisect import bisect_left
import sys
from .lock import combine, truncate, pick, summarize, CURRENT, CASES, perf
from .base import load, seal, write, dump, guard, read
from .sheet import build
from .extended import check_overlap
from .publish import verify_pair


def run(root, ref, ev, lock, core, steps, more, extra_lock, orig, fast):
    guard(root, ref)
    verify_pair(orig, fast)
    checks = load(ev / "pins.json")
    for f in [core, steps, lock]:
        assert seal(f) == checks[f.name]
    days, paths, jobs, pins = combine([core, steps])
    assert pins == load(lock / "pins.json")
    dt, addition, _, hashes = combine([more])
    assert hashes == load(extra_lock / "pins.json")
    assert dt == days[: bisect_left(days, "2020")]
    check_overlap(addition, truncate(days, paths, "2020"))
    print("overlap matches training")
    del addition
    main = [k for k in jobs if not k.startswith("atr_small_")]
    winner = load(ev / "pooled.json")[0]["winner"]
    out = []
    for cut in range(2015, 2022):
        _, train = summarize(truncate(days, paths, str(cut)))
        w, n = pick(train, main)
        out.append(
            dict(
                train_end=days[bisect_left(days, str(cut)) - 1],
                names=len(main),
                passed=n,
                winner=w,
                leader_s=train[w]["score"] if w else None,
                leader_dd=train[w]["worst"] if w else None,
                current_s=train[CURRENT]["score"],
                current_dd=train[CURRENT]["worst"],
                fixed_s=train[winner]["score"],
                fixed_dd=train[winner]["worst"],
            )
        )
    assert out[-2]["winner"] == winner
    write(root / "training_ends.csv", out)
    print("selection sensitivity", [(r["train_end"], r["winner"]) for r in out])
    years = []
    for k in sorted(
        {
            winner,
            CURRENT,
            "step_ref_NT12",
            "old_027_B_C18R60",
            "step_n8_NT12",
            "atr_main_2_raw",
            "atr_small_2_raw",
        }
        | {r["winner"] for r in read(lock / "locked_2020.csv") if r["winner"]}
    ):
        for m, a in zip(CASES, paths[k], strict=True):
            cumulative = 1.0
            for y in range(2010, 2020):
                i, j = [bisect_left(days, str(c)) for c in (y, y + 1)]
                p = perf(a[i : j + 1])
                cumulative *= 1 + p["total"]
                years.append(
                    dict(
                        strategy=k, mode=m, year=y, start=days[i], end=days[j - 1], **p
                    )
                )
            assert abs(cumulative - a[j] / a[0]) < 1e-9
    write(root / "training_years.csv", years)
    dump(
        root / "pins.json",
        {
            f.name: seal(f)
            for f in (ev, lock, core, steps, more, extra_lock, orig, fast)
        },
    )
    build(root / "primary.xlsx", ev, lock)
    print("primary workbook and paths verified")


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
