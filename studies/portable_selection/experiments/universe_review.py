"""Paired account attribution, size of overlap and conditional diagnostics."""

import sys
import csv
import gzip
from collections import defaultdict
from pathlib import Path
import numpy as np
from studies.manage import digest
from .common import guard, read, write, load, dump, seal, PIT_SHA
from .universe_quality import BOOK, TAPES
from .universe_lists import START
from .universe_stats import evaluate
from .universe_split import decompose
from .cn_analysis import PINS, MODES

LEDGER = "9cac6f6755f900e204b7867cbe3aa714d8ebf3d00bcd5f664417bace8b49d8ad"
QUALITY = "809acfb1df7ba3530d389b70eb496cf9c5edc1bdb94fbfbaa29022afc34a1a38"


def review(root, storage, data):
    guard(root)
    assert digest(data / "manifest.json") == PIT_SHA
    for k, h in [
        ("012", PINS["012"]),
        ("034", BOOK),
        ("035", TAPES),
        ("036", LEDGER),
        ("037", QUALITY),
    ]:
        assert seal(storage / k) == h
    src = storage / "036"
    plan = storage / "034"
    choices = read(plan / "choices.csv")
    levels = load(src / "meta.json")["days"]
    loc = levels.index(START)
    prior = storage / "012"
    with np.load(src / "nav.npz") as new, np.load(prior / "nav.npz") as old:
        for arm in ["all", "CSI"]:
            for mode in MODES:
                for s in ["base", "delay"]:
                    assert np.array_equal(
                        new[s + "__L_" + arm + "__" + mode],
                        old[s + "__" + arm + "__" + mode],
                    )
        for k in new.files:
            if not k.split("__")[1].startswith("L_"):
                assert np.all(new[k][: loc + 1] == 1e7)
    print("8 control NAVs verified; shared cold starts verified")
    sets = {
        "long": evaluate(src, root / "long", start=levels[0], control="L_CSI"),
        "main": evaluate(src, root / "main", start=START),
    }
    metrics = {}
    for window, group in sets.items():
        for key, items in group.items():
            for row in items:
                if row["arm"].startswith("L_") != (window == "long"):
                    continue
                pair = metrics.setdefault((row["arm"], row["case"]), {})
                if key == "robust":
                    pair.update(row)
                if key == "paired":
                    pair.update(
                        {k: v for k, v in row.items() if k.endswith(("_lo", "_hi"))}
                    )
                if key == "periods":
                    if row["scenario"] == "base":
                        if row["period"] == "full":
                            pair.update(row)
                        elif row["period"] in ("early", "late", "recent"):
                            pair[row["period"]] = row["sharpe"]
                    elif row["scenario"] == "delay" and row["period"] == "full":
                        pair.update(delay_sharpe=row["sharpe"], delay_mdd=row["mdd"])
    pickstats = {}
    for arm in load(plan / "arms.json"):
        rows = [
            x
            for x in choices
            if x["universe"] == arm and (arm.startswith("L_") or x["week"] >= START)
        ]
        total = sum(int(x["slots"]) for x in rows)
        pickstats[arm] = dict(
            weeks=len(rows),
            mean_n=np.mean([int(r["size"]) for r in rows]),
            mean_members=np.mean([int(r["eligible_inside"]) for r in rows]),
            slots=total / len(rows),
            overlap=sum(int(x["overlap"]) for x in rows) / len(rows),
            candidate_in=sum(int(x["inside"]) for x in rows) / total,
        )
    targets = [
        "F300",
        "F200",
        "F250",
        "F350",
        "F500",
        "F800",
        "F1000",
        "total",
        "no_liq",
        "amount",
        "quarter",
        "in_pool",
        "in_pick",
        "all",
    ]
    decompose(root, plan / "choices.csv", src, data, targets)
    bytag = defaultdict(list)
    for x in read(src / "trades.csv"):
        bytag[x["tag"]].append(x)
    daily = []
    rows = []
    for r in read(src / "accounts.csv"):
        if r["scenario"] != "base":
            continue
        a, m = r["arm"], r["case"]
        key = "base__" + a + "__" + m
        t = bytag[key]
        point = 0 if a.startswith("L_") else loc
        with gzip.open(src / (key + "_daily.csv.gz"), "rt", encoding="utf-8-sig") as f:
            days = list(csv.DictReader(f))[point:]
        x = metrics[a, m]
        assert (
            len(days) == x["days"]
            and len(t) == int(r["buys"])
            and min(q["entry"] for q in t) >= levels[point]
        )
        cash = {
            j: sum(float(z["net"]) for z in t if int(z["member"]) == j) / 1e4
            for j in [0, 1]
        }
        assert abs(cash[0] + cash[1] - 1000 * x["total"]) < 1e-5
        x.update(
            **pickstats[a],
            buys=len(t),
            exposure=np.mean([float(z["mv"]) / float(z["nav"]) for z in days]),
            bought_in=sum(int(z["member"]) for z in t) / len(t),
            net_in=cash[1],
            net_out=cash[0],
            large=int(r["same_day_large"]),
            checks=int(r["watch"]),
            gap=int(r["gaps"]),
            proxy=int(r["proxy"]),
            conversions=int(r["conversions"]),
        )
        rows.append(x)
        print(
            a,
            m,
            *[
                round(x[k], 4)
                for k in [
                    "cagr",
                    "sharpe",
                    "mdd",
                    "late",
                    "recent",
                    "exposure",
                    "bought_in",
                    "roll_pass",
                    "drop_max_mdd",
                ]
            ],
            x["passpair"],
            x["gap"],
        )
    write(root / "report.csv", rows)
    combined = []
    with np.load(src / "nav.npz") as z:
        for a, m in metrics:
            if a.startswith("L_"):
                continue
            tag = "base__" + a + "__" + m
            combined.append((a + "__" + m, z[tag][loc + 1 :] / 1e7))
        for i, d in enumerate(levels[loc:]):
            daily.append(dict(day=d, **{k: v[i] for k, v in combined}))
    write(root / "daily.csv", daily)
    dump(
        root / "checks.json",
        dict(
            controls=8,
            accounts=len(rows) * 2,
            attempts=sum(int(t["attempts"]) for t in read(src / "accounts.csv")),
            unresolved=sum(r["gap"] for r in rows),
            actions=sum(r["checks"] for r in rows),
        ),
    )


if __name__ == "__main__":
    review(*map(Path, sys.argv[1:]))
