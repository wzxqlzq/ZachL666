"""Replay with full cash, warm prices and no prior orders or positions at each start."""

from copy import copy
from pathlib import Path
from zipfile import ZipFile
from io import BytesIO, StringIO
from multiprocessing import get_context
import json
import sys
import csv
import lzma
import shutil
import numpy as np
from studies.cn_cross.experiments.overfit import PINS, ARCH, KEYS
from studies.cn_cross.experiments.adaptive import inputs, trial, grid, REFS
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.validation.metrics import performance
from studies.manage import digest
from vnpy_research.reporting import write_json

P = ROOT / "037"
PIN37 = "ae1e03f4d0ad77d39efe365c2687924e8502833c2b3b71fab401b64a42817abd"


def init(env):
    global active_env
    active_env = env


def one(arg):
    year, k = arg
    h, v, calendar, signals, baseline = active_env
    temp = copy(v)
    temp.pools = dict(v.pools)
    temp.pools[REFS["B"]] = [
        w if d >= str(year) else frozenset()
        for d, w in zip(v.days, v.pools[REFS["B"]], strict=True)
    ]
    cutoff = next(i for i, d in enumerate(v.days[120:]) if d >= str(year))
    file = StringIO()
    scene = "from" + str(year)
    _, audit, _, nav, _, _ = trial(
        (h, temp, calendar, signals, baseline),
        k,
        grid()[k],
        scene,
        (),
        csv.writer(file),
    )
    assert (nav[: cutoff + 1] == INITIAL).all()
    return nav, audit, file.getvalue()


def measured(x):
    y = np.r_[1.0, np.cumprod(1 + x)]
    p = performance(y, x)
    return {f: p[f] for f in ("total", "annual", "sharpe", "drawdown")}


def run(root, data):
    sig, files = seal(P)
    assert sig == PIN37
    for n, h in files.items():
        if n.startswith("source/"):
            assert digest(CODE / n[7:]) == h
    write_json(root / "parent.json", dict(parent=P.name, pin=sig, files=files))
    dest = root / "source/experiments/overfit_reset.py"
    dest.parent.mkdir(parents=True)
    shutil.copyfile(__file__, dest)
    assert digest(ARCH / next(iter(PINS))) == next(iter(PINS.values()))
    with ZipFile(ARCH / next(iter(PINS))) as z:
        with np.load(BytesIO(z.read("035/normal_nav.npz"))) as nv:
            archive = {k: nv["normal_" + k] for k in grid()}
    walks = read(P / "walk.csv")
    more = {(int(x["year"]), x["chosen"]) for x in walks}
    jobs = [(2017, k) for k in KEYS] + sorted(
        {(y, k) for y in range(2020, 2027) for k in KEYS} | more
    )
    env = inputs(root, data, grid())
    days = env[1].days[120:]
    assert days == json.loads((P / "calendar.json").read_bytes())
    checked = []
    out = []
    paths = {}
    returns = {}
    with (
        get_context("fork").Pool(2, initializer=init, initargs=(env,)) as pool,
        lzma.open(root / "reset_orders.csv.xz", "xt", preset=2, newline="") as f,
    ):
        csv.writer(f).writerow(
            "scenario strategy day symbol entry signal side layer qty price reason".split()
        )
        for index, ((year, k), (nav, a, orders)) in enumerate(
            zip(jobs, pool.imap(one, jobs), strict=True), 1
        ):
            checked.append(a)
            f.write(orders)
            paths[f"{year}_{k}"] = nav
            if year == 2017:
                assert np.array_equal(archive[k], nav)
            else:
                left = next(i for i, d in enumerate(days) if d >= str(year))
                right = next(
                    (i for i, d in enumerate(days) if d >= str(year + 1)), len(days)
                )
                origin = np.r_[INITIAL, archive[k]]
                reset = np.r_[INITIAL, nav]
                annual = np.diff(reset) / reset[:-1]
                raw = np.diff(origin) / origin[:-1]
                returns[year, k] = annual[left:right]
                for period, end in [("year", right)] + (
                    [("through", len(days))] if year in (2022, 2025) else []
                ):
                    before = measured(raw[left:end])
                    after = measured(annual[left:end])
                    out.append(
                        dict(
                            year=year,
                            strategy=k,
                            window=period,
                            start=days[left],
                            end=days[end - 1],
                            days=end - left,
                            **after,
                            **{"carry_" + name: x for name, x in before.items()},
                            delta=after["sharpe"] - before["sharpe"],
                        )
                    )
            if index % 6 == 0 or index == len(jobs):
                print(index, len(jobs), flush=True)
    write(root / "reset.csv", out)
    write(root / "audit.csv", checked)
    with (root / "reset_nav.npz").open("xb") as target:
        np.savez_compressed(target, **paths)
    periods = []
    for summary in read(P / "stitched.csv"):
        start = int(summary["start_year"])
        w = [r for r in walks if r["gap"] == summary["gap"] and int(r["year"]) >= start]
        for k in ["selection", *KEYS]:
            r = np.concatenate(
                [
                    returns[int(x["year"]), x["chosen"] if k == "selection" else k]
                    for x in w
                ]
            )
            assert len(r) == int(summary["days"])
            periods.append(
                dict(
                    start_year=start,
                    gap=summary["gap"],
                    strategy=k,
                    days=len(r),
                    **measured(r),
                )
            )
    write(root / "reset_joined.csv", periods)
    print("verified", len(jobs), len(out), max(x["max_error"] for x in checked))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
