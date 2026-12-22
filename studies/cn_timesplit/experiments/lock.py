"""Preserve the cutoffs and drawdown-constrained choices without reading test runs."""

from pathlib import Path
from bisect import bisect_left
import sys
from hashlib import sha256
import numpy as np
from .base import REF, guard, seal, load, dump, write
from .run import CASES, perf, MAIN

THREE = [MAIN, "22N-25-FR", "24A-25-FR"]
CURRENT = "CSI_" + MAIN + "_n8"


def groups():
    items = {}
    spec = load(REF / "weekly/spec.json")
    for p, pool in [("CSI", "沪深300"), ("F300", "自主300")]:
        base = p + "_" + MAIN
        items[pool + " · 全部177组"] = (base, [p + "_" + key for key in spec])
        items[pool + " · 三候选"] = (base, [p + "_" + key for key in THREE])
        items[pool + " · 仓位120组"] = (
            base,
            [p + "_" + key for key, r in spec.items() if r["group"] == "grid"],
        )
        for key in THREE:
            items[pool + " · " + key] = (
                p + "_" + key,
                [p + "_" + s for s in spec if s == key or s.startswith(key + "_")],
            )
    for k, v in [("B", "cap80"), ("D", "R4_long"), ("F", "TW8")]:
        y = [
            f"old_{t}"
            for t, (pool, _) in load(REF / "weekly/mapping.json")["plans"].items()
            if pool == k
        ]
        items["旧单仓 · " + v] = ("CSI_" + MAIN, y)
    for size, t in [("main", "1000万"), ("small", "10万")]:
        prefix = "atr_" + size + "_"
        choices = [
            prefix + str(n) + "_" + z
            for n in [1, 2]
            for z in ["plain", "raw", "both", "layer", "lock"]
        ]
        extra = [
            prefix + str(n) + "_" + z
            for n in [1, 2]
            for z in [
                "covered",
                "cost",
                "target_raw",
                "target_both",
                "target_lock",
                "target_layer",
            ]
        ]
        items["ATR · " + t] = (prefix + "2_plain", choices)
        items["ATR · " + t + "含补充"] = (prefix + "2_plain", choices + extra)
        items["ATR · " + t + "仅2N"] = (prefix + "2_plain", choices[5:])
    for k, title in [
        ("ref", "cap80"),
        ("D", "R4_long"),
        ("F", "TW8"),
        ("n8", "周八只"),
    ]:
        prefix = "step_" + k + "_"
        items["阶梯与退出 · " + title] = (
            prefix + "NT12",
            [
                prefix + x
                for x in [
                    "FS",
                    "FST00",
                    "FST12",
                    "N",
                    "NT00",
                    "NT12",
                    "F20T12",
                    "pyramid",
                    "dual",
                    "dual25",
                ]
                + [f"{t}{n:02d}" for t in "FLU" for n in [5, 10, 15, 20]]
            ],
        )
    return items


def pair(scores):
    return dict(
        score=min(row["sharpe"] for row in scores),
        growth=min(row["cagr"] for row in scores),
        worst=max(row["dd"] for row in scores),
    )


def pick(summary, names):
    ok = [k for k in names if summary[k]["worst"] <= 0.3]

    def key(k):
        return (
            -summary[k]["score"],
            -summary[k]["growth"],
            summary[k]["worst"],
            k,
        )

    return (min(ok, key=key) if ok else ""), len(ok)


def combine(folders):
    data = {}
    days = None
    spec = {}
    hashes = {}
    for f in folders:
        labels = load(f / "days.json")
        if days is None:
            days = labels
        assert days == labels
        aliases = load(f / "alias.json")
        jobs = load(f / "jobs.json")
        spec.update(jobs)
        with np.load(f / "curves.npz") as curves:
            cache = {k: curves[k] for k in curves}
        for k, src in aliases.items():
            if src + "__auction" not in cache:
                continue
            assert k not in data, k
            data[k] = [cache[src + "__" + m] for m in CASES]
            assert all(
                len(x) == len(days) + 1 and np.isfinite(x).all() and np.min(x) > 0
                for x in data[k]
            )
        hashes[f.name] = seal(f)
    assert len(data) == len(spec)
    return days, data, spec, hashes


def truncate(days, paths, cut):
    end = bisect_left(days, cut)
    assert end >= 2 and days[end - 1] < cut
    return {k: [x[: end + 1] for x in pair] for k, pair in paths.items()}


def summarize(data):
    rows = []
    summary = {}
    for key, paths in data.items():
        scores = [perf(x) for x in paths]
        token = sha256(b"".join(x.tobytes() for x in paths)).hexdigest()
        summary[key] = dict(**pair(scores), token=token)
        rows.extend(
            dict(strategy=key, mode=m, **s) for m, s in zip(CASES, scores, strict=True)
        )
    return rows, summary


def run(root, ref, *folders):
    guard(root, ref)
    days, curves, spec, pins = combine(folders)
    assert days[0] == "2010-11-08" and days[-1] == "2020-12-31" and len(spec) == 791
    dump(root / "pins.json", pins)
    dump(root / "jobs.json", spec)
    rules = groups()
    assert set(s for _, keys in rules.values() for s in keys) == set(spec)
    dump(root / "families.json", rules)
    later = set()
    for cut in ("2020", "2021"):
        rows, summary = summarize(truncate(days, curves, cut))
        write(root / ("scores_" + cut + ".csv"), rows)
        selections = []
        for label, (base, keys) in rules.items():
            best, n = pick(summary, keys)
            selections.append(
                dict(
                    group=label,
                    baseline=base,
                    winner=best,
                    count=len(keys),
                    passed=n,
                    cut=cut,
                    train_end=days[bisect_left(days, cut) - 1],
                )
            )
            if best:
                later.add(best)
            later.add(base)
        write(root / ("locked_" + cut + ".csv"), selections)
        print(cut, len(selections), len([r for r in selections if r["winner"]]))
    later.update(
        ["CSI_" + k for k in THREE]
        + ["F300_" + k for k in THREE]
        + [CURRENT, "F300_" + MAIN + "_n8"]
    )
    dump(root / "late.json", sorted(later))
    dump(root / "last.json", [k for k in spec if k.startswith("atr_")] + [CURRENT])
    dump(
        root / "early.json",
        [k for k in sorted(later) if spec[k]["pool"].startswith("CSI")],
    )
    print("unique pairs", len({s["token"] for s in summary.values()}))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
