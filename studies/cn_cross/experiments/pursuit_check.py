"""Separate stress run against a pinned search, with fresh cash and fills."""

from pathlib import Path
from hashlib import sha256
import gzip
import sys
import json
import shutil
import numpy as np
from studies.manage import digest
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.strategies.pursuit import portfolios
from studies.cn_cross.experiments.pursuit import prepare, sleeve, merge, writer
from vnpy_research.reporting import write_json


def seal(src):
    hashes = {
        str(f.relative_to(src)): digest(f)
        for f in sorted(src.rglob("*"))
        if f.is_file() and "tmp" not in f.relative_to(src).parts
    }
    return sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(), hashes


def run(root, data, counter, pin):
    assert __debug__ and counter.isdigit()
    src = ROOT / counter
    sig, hashes = seal(src)
    assert sig == pin
    for f in [
        "strategies/pursuit.py",
        "experiments/pursuit.py",
        "validation/pursuit_audit.py",
        "validation/pursuit_summary.py",
        "validation/pursuit_stats.py",
    ]:
        assert digest(CODE / f) == hashes["source/" + f]
    assert digest(root / "plan.md") == hashes["plan.md"]
    write_json(root / "parent.json", dict(counter=counter, pin=pin, files=hashes))
    fixed = root / "search"
    fixed.mkdir()
    for path, h in hashes.items():
        if "source" in Path(path).parts or path == "bars.npy":
            continue
        target = fixed / path
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as file, (src / path).open("rb") as old:
            shutil.copyfileobj(old, file)
        assert digest(target) == h
    env = prepare(root, data)
    days = env[1].days[120:]
    assert digest(root / "bars.npy") == hashes["bars.npy"]
    scores = {r["strategy"]: r for r in read(fixed / "scores.csv")}
    rows = read(fixed / "tables/selected.csv")
    seq = portfolios()
    results = []
    memo = []
    checks = []
    daily = root / "stress_nav"
    daily.mkdir()
    with gzip.open(
        root / "stress_fills.csv.gz", "xt", newline="", compresslevel=2
    ) as file:
        tickets = writer(file)
        for i, r in enumerate(rows, 1):
            key = r["strategy"]
            parts = seq[key]
            top = r["top3"].split("|")
            assert len(set(top)) == 3 and scores[key]["winner"] == top[0]
            info = dict(strategy=key, why=r["reasons"], excluded=top[0], top3=r["top3"])
            for scene, double, drop in [
                ("base", False, ()),
                ("double", True, ()),
                ("drop1", False, top[:1]),
                ("drop3", False, top),
            ]:
                with exclusive():
                    books = [
                        sleeve(
                            env,
                            k,
                            m,
                            len(parts),
                            tickets,
                            checks,
                            [],
                            key + "_" + scene,
                            drop,
                            double,
                        )
                        for k, m in parts
                    ]
                    row, nav, _ = merge(key, books, days)
                    if scene == "base":
                        with np.load(fixed / "daily" / (key + ".npz")) as old:
                            assert np.array_equal(nav, old["nav"])
                        for f, v in row.items():
                            if isinstance(v, str):
                                assert v == scores[key][f]
                            else:
                                assert abs(v - float(scores[key][f])) < 1e-8
                    else:
                        np.savez_compressed(
                            daily / (key + "_" + scene + ".npz"), nav=nav
                        )
                    results.append(dict(scenario=scene, excluded="|".join(drop), **row))
                    for field in (
                        "sharpe",
                        "annual",
                        "drawdown",
                        "post_sharpe",
                        "post_drawdown",
                        "usage",
                        "effective",
                        "peak",
                        "rate",
                        "total",
                        "adds",
                        "entries",
                    ):
                        info[scene + "_" + field] = row[field]
                    del books
            info["robust"] = int(
                info["base_drawdown"] >= -0.30
                and info["base_post_sharpe"] >= 1
                and info["double_sharpe"] >= 1
                and info["double_drawdown"] >= -0.3
                and info["drop1_total"] > 0
            )
            memo.append(info)
            print(
                i,
                len(rows),
                key,
                round(info["base_sharpe"], 3),
                round(info["double_sharpe"], 3),
                info["robust"],
                flush=True,
            )
    memo.sort(key=lambda x: -x["base_sharpe"])
    write(root / "stress.csv", results)
    write(root / "audit.csv", checks)
    write(root / "decision.csv", memo)
    print(len(results), len(checks), sum(int(x["robust"]) for x in memo))


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
