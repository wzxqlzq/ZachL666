"""Locked account-level overfit checks. Does not change or optimize any trading rule."""

import csv
import io
import json
import sys
import hashlib
import shutil
from pathlib import Path
from zipfile import ZipFile
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.drawdown import write, INITIAL
from studies.cn_cross.validation.metrics import performance, sharpe
from studies.cn_cross.validation.overfit_cscv import diagnose
from studies.cn_cross.validation.overfit_walk import FIXED, walk
from vnpy_research.reporting import write_json

ARCH = Path("/mnt/data/cn_cross")
PINS = {
    "036/CSI300_adaptive.zip": "22832db18d90d849b2b986a9a7561a9d278429bc150262b2ccd80a2f01503c14",
    "033/CSI300_dynamic.zip": "6fef2a5910a218367c69b7030908a9b6357c75dd0c3bffbbe6b93ea94e5d146d",
    "029/CSI300_pursuit.zip": "bbaff3dc81dd21ea387a5f7adaffb25226e614b68727ebe317285566fc964a11",
}
FOCUS = FIXED["focus"]
KEYS = list(FIXED.values()) + ["30A-26-FH", "30A-26-VR"]


def record(root):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    hashes = {}
    for folder in ("experiments", "validation"):
        for f in (CODE / folder).glob("*overfit*"):
            t = root / "source" / folder / f.name
            t.parent.mkdir(exist_ok=True, parents=True)
            assert not t.exists()
            shutil.copyfile(f, t)
            hashes[str(t.relative_to(root))] = digest(t)
    write_json(
        root / "overfit.json",
        dict(
            archives=PINS,
            focus=FOCUS,
            keys=KEYS,
            hashes=hashes,
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
        ),
    )


def readcsv(z, name):
    return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig"))))


def load_archives(root):
    daily = {}
    family = {}
    index = []
    fingerprints = {}
    all_paths = {}
    stress = []
    for name, pin in PINS.items():
        assert digest(ARCH / name) == pin
        with ZipFile(ARCH / name) as z:
            assert z.testzip() is None
            for line in z.read("SHA256SUMS").decode().splitlines():
                h, member = line.split("  ", 1)
                assert hashlib.sha256(z.read(member)).hexdigest() == h
            if name.startswith("036"):
                days = json.loads(z.read("035/days.json"))
                assert (
                    days[0] == "2017-01-03"
                    and days[-1] == "2026-12-16"
                    and len(days) == 2417
                )
                assert json.loads(z.read("035/run.json"))["references"] == verify(
                    "cn_cross"
                )
                for folder, f in [
                    ("strategies", "adaptive.py"),
                    ("strategies", "adaptive_signal.py"),
                    ("experiments", "adaptive.py"),
                    ("validation", "adaptive_size.py"),
                    ("validation", "adaptive_selection.py"),
                ]:
                    assert hashlib.sha256(
                        z.read("035/source/" + folder + "/" + f)
                    ).hexdigest() == digest(CODE / folder / f)
                for f in ["035/stress.csv", "036/supplement.csv"]:
                    for row in readcsv(z, f):
                        if (
                            row["strategy"] in KEYS
                            and row["scenario"] != "normal"
                            and not any(
                                q["strategy"] == row["strategy"]
                                and q["scenario"] == row["scenario"]
                                for q in stress
                            )
                        ):
                            stress.append(
                                {
                                    t: row[t]
                                    for t in [
                                        "strategy",
                                        "scenario",
                                        "sharpe",
                                        "annual",
                                        "drawdown",
                                        "post_sharpe",
                                        "post_drawdown",
                                    ]
                                }
                            )
                sets = [("035", "035/normal.csv", "035/normal_nav.npz", 184)]
            elif name.startswith("033"):
                assert json.loads(z.read("030/days.json")) == days
                sets = [
                    ("030", "030/normal.csv", "030/nav.npz", 108),
                    ("031", "031/near.csv", "031/nav.npz", 39),
                ]
            else:
                assert (
                    json.loads(z.read("prior/search/inputs.json"))["days"][120:] == days
                )
                sets = [
                    ("027", "prior/search/scores.csv", "prior/search/daily/", 242),
                    ("029", "scores.csv", "daily/", 66),
                ]
            for run, table, curve, n in sets:
                items = [
                    x
                    for x in readcsv(z, table)
                    if x.get("scenario", "normal") == "normal"
                ]
                assert len(items) == n, (run, len(items))
                if run == "035":
                    items.sort(
                        key=lambda x: (
                            KEYS.index(x["strategy"])
                            if x["strategy"] in KEYS
                            else len(KEYS),
                            x["strategy"],
                        )
                    )
                nv = (
                    np.load(io.BytesIO(z.read(curve)))
                    if curve.endswith("npz")
                    else None
                )
                for x in items:
                    code = x["strategy"]
                    key = code if run == "035" else run + "_" + code
                    if nv is None:
                        with np.load(io.BytesIO(z.read(curve + code + ".npz"))) as raw:
                            nav = raw["nav"]
                    else:
                        nav = nv["normal_" + code]
                    assert len(nav) == len(days) and (nav > 0).all()
                    lev = np.r_[INITIAL, nav]
                    ret = np.diff(lev) / lev[:-1]
                    stats = performance(lev, ret)
                    for t in ("sharpe", "annual", "drawdown"):
                        assert abs(stats[t] - float(x[t])) < 1e-10
                    sig = hashlib.sha256(nav.tobytes()).hexdigest()
                    ref = fingerprints.setdefault(sig, key)
                    if ref == key:
                        all_paths[key] = ret
                        if run == "035":
                            family[key] = ret
                    if run == "035":
                        daily[key] = nav
                    index.append(
                        dict(
                            run=run,
                            strategy=key,
                            representative=ref,
                            unique=int(key == ref),
                            sha=sig,
                            sharpe=stats["sharpe"],
                            annual=stats["annual"],
                            drawdown=stats["drawdown"],
                        )
                    )
                if nv is not None:
                    nv.close()
    assert len(index) == 639 and len(family) == 123 and all(k in family for k in KEYS)
    assert len(stress) == 36
    assert max(family, key=lambda k: sharpe(family[k])) == FOCUS
    write(root / "universe.csv", index)
    write(root / "existing_stress.csv", stress)
    write_json(root / "calendar.json", days)
    with (root / "returns.npz").open("xb") as fp:
        np.savez_compressed(fp, **all_paths)
    print("checked", len(index), len(family), len(all_paths), flush=True)
    return family, all_paths, daily, days


def main(root):
    from studies.cn_cross.validation.overfit_bootstrap import bootstrap

    record(root)
    family, extended, daily, days = load_archives(root)
    all_summaries = []
    for name, paths in (("current", family), ("extended", extended)):
        detail, summary = diagnose(paths, days, FOCUS)
        write(root / (name + "_splits.csv"), detail)
        all_summaries.extend(dict(family=name, **x) for x in summary)
        print("symmetry", name, len(detail), flush=True)
    write(root / "cscv.csv", all_summaries)
    rolls, summary = walk(family, days)
    write(root / "walk.csv", rolls)
    write(root / "stitched.csv", summary)
    periods = []
    for k in KEYS:
        for name, beg, end in [
            ("full", 0, len(days)),
            ("earlier", 0, 1217),
            ("later", 1217, len(days)),
            (
                "recent",
                next(i for i, day in enumerate(days) if day >= "2025"),
                len(days),
            ),
        ]:
            x = family[k][beg:end]
            levels = np.r_[1, np.cumprod(1 + x)]
            periods.append(
                dict(
                    strategy=k,
                    segment=name,
                    start=days[beg],
                    end_day=days[end - 1],
                    **performance(levels, x),
                )
            )
    write(root / "periods.csv", periods)
    bootstrap(root, extended, family, KEYS)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
