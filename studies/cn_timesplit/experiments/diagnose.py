import sys
from pathlib import Path
from .base import read, guard, load, dump, write, seal
from .lock import combine, truncate, summarize, pick, groups, CASES, CURRENT
from bisect import bisect_left
import numpy as np


def episode(days, x):
    y = x / np.maximum.accumulate(x) - 1
    j = int(y.argmin())
    i = int(x[: j + 1].argmax())
    end = np.flatnonzero(x[j:] >= x[i])
    return dict(
        peak="起始现金" if i == 0 else days[i - 1],
        bottom=days[j - 1],
        recovery=days[j + end[0] - 1] if len(end) else "至训练末未恢复",
        drawdown=-float(y[j]),
    )


def run(root, ref, lock, *batches):
    guard(root, ref)
    days, nav, jobs, checks = combine(batches)
    assert load(lock / "pins.json") == checks and jobs == load(lock / "jobs.json")
    dump(root / "upstream.json", dict(fit=checks, lock=seal(lock)))
    clip = truncate(days, nav, "2020")
    rows, scores = summarize(clip)
    assert all(
        all(str(r[k]) == x[k] for k in r)
        for r, x in zip(rows, read(lock / "scores_2020.csv"), strict=True)
    )
    detail = []
    selection = []
    for k, paths in clip.items():
        for x, m in zip(paths, CASES, strict=True):
            detail.append(dict(strategy=k, mode=m, **episode(days, x)))
    write(root / "drawdowns.csv", detail)
    stats = {}
    for p in ["沪深300", "自主300"]:
        g = groups()[p + " · 全部177组"][1]
        leader = min(
            g,
            key=lambda k: (
                -scores[k]["score"],
                -scores[k]["growth"],
                scores[k]["worst"],
                k,
            ),
        )
        risk = min(g, key=lambda k: (scores[k]["worst"], -scores[k]["score"], k))
        for k, reason in [(leader, "仅按夏普"), (risk, "仅按回撤")]:
            selection.append(dict(group=p, reason=reason, strategy=k, **scores[k]))
        stats[p] = dict(qualified=pick(scores, g)[1], minworst=scores[risk]["worst"])
    eligible = [k for k in jobs if not k.startswith("atr_small_")]
    winner, n = pick(scores, eligible)
    selection.append(
        dict(
            group="1000万汇总", reason="合格后按夏普", strategy=winner, **scores[winner]
        )
    )
    write(root / "supplement.csv", selection)
    count = {}
    for k, s in scores.items():
        if k in eligible:
            count[s["token"]] = s["worst"] <= 0.30
    stats["main"] = dict(
        names=len(eligible),
        ok=n,
        distinct=len(count),
        passed=sum(count.values()),
        winner=winner,
    )
    stats["sessions"] = bisect_left(days, "2020")
    dump(root / "audit.json", stats)
    print(stats)
    print([x for x in detail if x["strategy"] == CURRENT])


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
