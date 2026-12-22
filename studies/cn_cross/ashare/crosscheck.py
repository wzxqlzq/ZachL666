"""Follow-up limited to the previously identified 2% bid guard and fixed stress cases."""

import sys
import shutil
from pathlib import Path
from dataclasses import asdict
import json
import numpy as np
from studies.manage import digest
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.adaptive import inputs, grid, REFS
from studies.cn_cross.ashare.replay import (
    AShareBook,
    terms,
    KEYS,
    policy,
    metrics,
    tape,
    stats,
    audit,
)
from studies.cn_cross.ashare.book import Execution
from vnpy_research.reporting import write_json

PINS = {
    "044": "6bbe37a6b7b1d85bb5ce1d56eba545b0f40e3a2b53dfcef3b34b516fd700bc4e",
    "045": "c46b21d4dd9f77aaf391aa043d1b3d085daf79a80cfde7752b7aaa253db54d2f",
    "046": "7f5b68ef5f7ca575c5fed4377a31854c8aded1967b9ce90c8818d28fa98b2061",
    "047": "ae45ed1046c0b9a37c59a97bae1fa8fbf43446faefd6f1d9614e0933f605133e",
    "048": "0016e2486a7f983629a0a3ee863fa4084fce158dcabd54dea2150c28d25e8081",
}


def check(root, data, db, src):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    for name, hsh in PINS.items():
        assert seal(ROOT / name)[0] == hsh
    base = ROOT / "047"
    for name, hsh in json.loads((base / "settings.json").read_bytes())["files"].items():
        assert digest(CODE / "ashare" / name) == hsh
    vset = {
        "repeat": Execution(guard=2),
        "guard02_slip10": Execution(guard=2, slip=0.001),
    }
    for n in [1, 3]:
        vset[f"guard02_cap0{n}"] = Execution(guard=2, share=n / 100)
        for g in [None, 2]:
            key = ("base" if g is None else "guard02") + f"_cap0{n}_slip10"
            vset[key] = Execution(guard=g, share=n / 100, slip=0.001)
    h, v, cal, signals, _ = inputs(root, data, grid())
    assert list(
        json.loads((root / "design.json").read_bytes())["config"]["markets"]
    ) == ["CN"]
    prices = terms(root, db, src, data, v)
    shutil.copytree(
        CODE / "ashare",
        root / "source/ashare",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    write_json(
        root / "protocol.json",
        dict(
            pins=PINS,
            profile="CN",
            args=sys.argv,
            cases={k: asdict(t) for k, t in vset.items()},
            purpose="post-hoc stress; keep 047 ranking unchanged",
        ),
    )
    daily = {}
    acc = []
    checks = []
    trading = []
    with np.load(base / "curves.npz") as prior:
        for k in KEYS:
            for name, engine in vset.items():
                b = AShareBook(
                    h, v, policy(k), v.pools[REFS["B"]], signals, prices, engine
                ).run(cal)
                checks.append(
                    dict(strategy=k, case=name, **audit(v, b.daily, b.orders))
                )
                nav = np.array([row["nav"] for row in b.daily])
                if name == "repeat":
                    assert np.array_equal(nav, prior[k + "__guard02"])
                daily[k + "__" + name] = nav
                acc.append(metrics(k, name, nav, v.days[120:]))
                trading.append(stats(k, name, b))
                print(
                    k,
                    name,
                    round(acc[-1]["sharpe"], 5),
                    round(acc[-1]["drawdown"], 5),
                    flush=True,
                )
                for r in b.daily:
                    r["holdings"] = json.dumps(r["holdings"], sort_keys=True)
                tape(root / (k + "__" + name + "_daily.csv.gz"), b.daily)
                tape(root / (k + "__" + name + "_orders.csv.gz"), b.orders)
    write(root / "accounts.csv", acc)
    write(root / "execution.csv", trading)
    write(root / "checks.csv", checks)
    with (root / "curves.npz").open("xb") as f:
        np.savez_compressed(f, **daily)
    print(len(checks), max(x["max_error"] for x in checks))


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))
