"""Preserve the primary ranking while completing matched stress coverage."""

from pathlib import Path
from multiprocessing import get_context
import json
import csv
import lzma
import sys
import hashlib
import numpy as np
from studies.cn_cross.experiments.adaptive import (
    inputs,
    worker,
    one,
    grid,
    label,
    fixed,
    raw,
)
from studies.cn_cross.experiments.drawdown import write, read, INITIAL
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.validation.metrics import sharpe
from studies.manage import digest
from vnpy_research.reporting import write_json

P = ROOT / "035"
PIN35 = "a5a39a7631350383e748258076c7352163a9a4581bfbc090afd32d00cecddf88"
SCENES = ("normal", "double", "common", "pool", "tw8", "reverse", "trend")
COVER = (
    [label("24A", c) for c in (25, 26, 28, 30)]
    + [label("30A", 26, m, "H") for m in "FVTBW"]
    + ["30A-25-VH"]
)


def diagnostics(root):
    dates = json.loads((P / "days.json").read_bytes())
    year = np.array([int(d[:4]) for d in dates])
    extra = []
    dedup = []
    summary = []
    gapgroups = []
    g = grid()
    normal = {x["strategy"]: x for x in read(P / "normal.csv")}
    with np.load(P / "normal_nav.npz") as nv:
        sig = {}
        for k in g:
            nav = nv["normal_" + k]
            sig[k] = hashlib.sha256(nav.tobytes()).hexdigest()
            y = np.r_[INITIAL, nav]
            r = np.diff(y) / y[:-1]
            cuts = {
                f"without{t}": sharpe(r[(year < t) | (year > t + 1)])
                for t in range(2017, 2026)
            }
            recent = r[year >= 2025]
            extra.append(
                dict(
                    strategy=k,
                    recent=sharpe(recent),
                    recent_ret=np.prod(1 + recent) - 1,
                    minimum=min(cuts.values()),
                    **cuts,
                )
            )
    for m in "VTBWLH":
        seen = set()
        diffs = []
        for k, x in g.items():
            if m not in (x["rule"], x["align"]):
                continue
            ref = fixed(x) if m in "VTBW" else raw(x)
            pair = (sig[k], sig[ref])
            if pair in seen:
                continue
            seen.add(pair)
            d = float(normal[k]["sharpe"]) - float(normal[ref]["sharpe"])
            dedup.append(dict(code=m, strategy=k, reference=ref, delta=d))
            diffs.append(d)
        summary.append(
            dict(
                code=m,
                count=len(diffs),
                up=sum(x > 1e-10 for x in diffs),
                same=sum(abs(x) <= 1e-10 for x in diffs),
                avg=np.mean(diffs),
                median=np.median(diffs),
            )
        )
    for value in ("over", "same", "one", "space"):
        subset = []
        for k, x in g.items():
            if not k.endswith("FR"):
                continue
            gap = x["center"] - x["entry"]
            bunch = (
                "over"
                if gap < 0
                else "same"
                if gap == 0
                else "one"
                if gap == 1
                else "space"
            )
            if bunch == value:
                subset.append(normal[k])

        def count(field, subset=subset):
            return sum(int(x[field]) for x in subset)

        gapgroups.append(
            dict(
                band=value,
                paths=len(subset),
                n=count("next_n"),
                cap=count("next_cap"),
                risk=count("next_budget"),
                either=count("next_any"),
                avg=np.mean([float(x["sharpe"]) for x in subset]),
            )
        )
    assert sum(x["paths"] for x in gapgroups) == 72
    for name, data in [
        ("time", extra),
        ("distinct", dedup),
        ("distinct_summary", summary),
        ("gap_summary", gapgroups),
    ]:
        write(root / (name + ".csv"), data)


def run(root, data):
    sig, files = seal(P)
    assert sig == PIN35
    for name, h in files.items():
        if name.startswith("source/"):
            assert digest(CODE / name[7:]) == h
    write_json(root / "parent.json", dict(prior=sig, files=files))
    g = grid()
    sub = {k: g[k] for k in COVER}
    env = inputs(root, data, sub)
    jobs = [(s, k, sub[k]) for s in SCENES for k in COVER]
    rows = []
    checks = []
    navs = {}
    matches = 0
    with (
        get_context("fork").Pool(2, initializer=worker, initargs=(env,)) as workers,
        np.load(P / "normal_nav.npz") as n,
        np.load(P / "stress_nav.npz") as p,
        lzma.open(root / "orders.csv.xz", "xt", newline="", preset=2) as f,
    ):
        csv.writer(f).writerow(
            "scenario strategy day symbol entry signal side layer qty price reason".split()
        )
        for i, ((x, a, _snap, nav, _heat, _peak), fills) in enumerate(
            workers.imap(one, jobs), 1
        ):
            key = x["scenario"] + "_" + x["strategy"]
            source = n if x["scenario"] == "normal" else p
            if key in source:
                assert np.array_equal(nav, source[key])
                matches += 1
            else:
                assert x["scenario"] != "normal"
            rows.append(x)
            checks.append(a)
            f.write(fills)
            navs[key] = nav
            if i % 10 == 0:
                print(i, matches, flush=True)
    assert len(navs) == 70 and matches == 28
    write(root / "supplement.csv", rows)
    write(root / "audit.csv", checks)
    with (root / "nav.npz").open("xb") as f:
        np.savez_compressed(f, **navs)
    diagnostics(root)
    print("matched", matches, "max cash error", max(x["max_error"] for x in checks))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
