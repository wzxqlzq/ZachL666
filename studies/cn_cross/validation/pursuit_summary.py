"""Registered filters, split period comparisons, matched adds and shortlist."""

import sys
import json
from pathlib import Path
from collections import defaultdict
import numpy as np
from studies.manage import verify
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.strategies.pursuit import portfolios, PLANS
from studies.cn_cross.validation.pursuit_stats import validate
from studies.cn_cross.validation.metrics import sharpe
from studies.cn_cross.validation.pyramid_stats import resample
from studies.cn_cross.experiments.funding import exclusive


def tags(parts):
    p = [PLANS[m] for k, m in parts]
    cap = all(not x["legacy"] for x in p)
    add = all(len(x["caps"]) == 2 for x in p)
    return dict(
        All=True,
        Single=len(p) == 1,
        Dual=cap,
        Cap20=cap and all(sum(x["caps"]) <= 0.20000000001 for x in p),
        Added=add,
        SimpleAdd=add and len(p) == 1,
        NoAdd=all(len(x["caps"]) == 1 for x in p),
        Blend=len(p) > 1,
        BlendCap=len(p) > 1 and cap,
        Trigger=len(p) == 1
        and parts[0][1]
        in ["N", "N9"] + [f + t for f in "FLU" for t in ("05", "10", "15", "20")],
    )


def run(root):
    assert (
        __debug__
        and root.resolve().parent == ROOT.resolve()
        and verify("cn_cross")
        == json.loads((root / "run.json").read_bytes())["references"]
    )
    seq = portfolios()
    scores = {r["strategy"]: r for r in read(root / "scores.csv")}
    assert list(scores) == list(seq) and len(read(root / "controls.csv")) == 33
    days = json.loads((root / "inputs.json").read_bytes())["days"][120:]
    tables = defaultdict(list)
    returns = {}
    years = np.array([int(x[:4]) for x in days])
    for key in seq:
        with np.load(root / "daily" / (key + ".npz")) as a:
            nav = np.r_[INITIAL, a["nav"]]
        rr = np.diff(nav) / nav[:-1]
        assert abs(sharpe(rr) - float(scores[key]["sharpe"])) < 1e-11
        returns[key] = rr
        for y in range(2017, 2027):
            seg = rr[years == y]
            tables["years"].append(
                dict(
                    strategy=key,
                    year=y,
                    ret=np.prod(1 + seg) - 1,
                    sharpe=sharpe(seg),
                    omit=sharpe(rr[years != y]),
                )
            )
    print("books", len(returns), flush=True)
    with exclusive():
        validate(returns, days, tables)
    chosen = defaultdict(list)

    def add(key, why):
        if key:
            chosen[key].append(why)

    for group in tags(seq["B_FS"]):
        group_keys = [k for k, p in seq.items() if tags(p)[group]]
        valid = [k for k in group_keys if scores[k]["eligible"] == "1"]
        valid.sort(key=lambda k: -float(scores[k]["sharpe"]))
        assert valid
        for i, key in enumerate(valid, 1):
            tables["ranking"].append(
                dict(
                    group=group,
                    rank=i,
                    count=len(valid),
                    tested=len(group_keys),
                    **scores[key],
                )
            )
            if i == 1 or (group == "All" and i <= 12):
                add(key, group + str(i))
    for key in ("B_FS", "D_FS", "B_F05", "B_L05"):
        add(key, "control")
    add(tables["walk"][0]["chosen"], "first_period")
    for key, why in chosen.items():
        tables["selected"].append(
            dict(strategy=key, reasons="|".join(why), top3=scores[key]["top3"])
        )
    for k in "BDF":
        keys = [k + "_" + s for s in ("N", "N9")] + [
            k + "_" + family + t for family in "FLU" for t in ("05", "10", "15", "20")
        ]
        with exclusive():
            samples = dict(
                zip(
                    keys,
                    resample(np.column_stack([returns[x] for x in keys]), 60),
                    strict=True,
                )
            )
        for key in keys[2:]:
            family = key[2]
            for base in dict.fromkeys(
                [k + ("_N9" if family == "U" else "_N"), k + "_" + family + "05"]
            ):
                if key == base:
                    continue
                lo, hi = np.quantile(samples[key] - samples[base], [0.025, 0.975])
                fields = {
                    f: float(scores[key][f]) - float(scores[base][f])
                    for f in [
                        "sharpe",
                        "post_sharpe",
                        "annual",
                        "drawdown",
                        "added",
                        "usage",
                    ]
                }
                tables["steps"].append(
                    dict(strategy=key, base=base, low60=lo, high60=hi, **fields)
                )
    dest = root / "tables"
    dest.mkdir()
    for k, items in tables.items():
        write(dest / (k + ".csv"), items)
    print({k: len(v) for k, v in tables.items()}, flush=True)
    print(list(chosen), flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
