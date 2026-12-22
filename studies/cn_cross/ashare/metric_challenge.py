"""Predefined weaker-of-two screens, rolling tests and stresses of old configurations."""

from dataclasses import replace
from collections import defaultdict
from multiprocessing import get_context
import gc
import json
import sys
from hashlib import sha256
import numpy as np
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.pursuit_check import seal
from .paired import (
    config,
    ROOT,
    KEYS,
    MECHANISMS,
    executions,
    validate_pairs,
    write_json,
    stats,
    tape,
)
from .retest import environment, ENV, replay
from .multi import metrics
from .trade_metrics import summarize

SRC = "063"
HASH = "9ff6807368ff36c9a75440a3c966630d4848fdd01900c8b01e0ace80467b7bdd"
PIN056 = "548020e39d5d153ff22c2375f3d271dfd21a18b8c4a9f7f22323d756cc8a74ce"
LARGE = ("sharpe", "annual", "sortino", "mar", "ir", "roll_p10")
SMALL = ("ulcer", "cvar95")
OBSERVE = (
    "calmar36",
    "pf",
    "mean_r",
    "mean_r_ex_top3",
    "pf_ex_top3",
    "roll_min",
    "2025_sharpe",
    "2022_sharpe",
)
SCENES = {
    "normal": (2017, False),
    "tight": (2017, True),
    "cash22": (2022, False),
    "cash25": (2025, False),
}


def screen(root, plans, links):
    src = ROOT / SRC
    assert seal(src)[0] == HASH
    m = json.loads((src / "mapping.json").read_bytes())
    assert m["alias"] == links and json.loads(json.dumps(plans)) == m["plans"]
    old = read(ROOT / "061/history.csv")
    lookup = {x["strategy"]: x for x in old}
    rows = read(src / "retested.csv")
    assert validate_pairs(rows, plans) == {"normal"}
    records = {(x["strategy"], x["case"]): x for x in rows}
    with np.load(src / "retested.npz") as nv:
        for (k, mech), x in records.items():
            nav = nv[k + "__" + mech]
            assert sha256(np.r_[INITIAL, nav].tobytes()).hexdigest() == x["sig"]
    mapped = []
    winners = {}
    unique = {}
    for k in links:
        cand = links[k]
        a, b = [records[cand, m] for m in MECHANISMS]
        identity = (a["sig"], b["sig"])
        canon = unique.setdefault(identity, cand)
        before = lookup[k]
        row = dict(
            strategy=k,
            account=cand,
            representative=canon,
            old_sharpe=before["sharpe"],
            old_annual=before["annual"],
            old_mdd=-float(before["drawdown"]),
            old_lower=int(before["lower"]),
            old_ok=int(before["eligible"]),
            ok=int(min(int(a["eligible"]), int(b["eligible"]))),
            auction=float(a["sharpe"]),
            guard=float(b["sharpe"]),
            auction_dd=float(a["mdd"]),
            guard_dd=float(b["mdd"]),
        )
        for key in (*LARGE, *SMALL, *OBSERVE, "mdd"):
            row[key] = (max if key in SMALL + ("mdd",) else min)(
                float(a[key]), float(b[key])
            )
        mapped.append(row)
        if k == canon:
            winners[k] = row
    assert len(winners) == len(unique)
    write(root / "all_policies.csv", mapped)
    asked = defaultdict(list)
    for k in KEYS:
        asked[k].append("frozen")
    for col in LARGE + SMALL:
        ranked = sorted(
            (
                t
                for t in winners.values()
                if t["old_lower"]
                and t["old_ok"]
                and t["ok"]
                and t["strategy"] not in KEYS
            ),
            key=lambda t: ((1 if col in SMALL else -1) * t[col], t["strategy"]),
        )
        asked[ranked[0]["strategy"]].append(col)
    # Keep a separate look at the highest paired Sharpe from all former non-finalists.
    nonfinal = [
        x
        for x in winners.values()
        if x["ok"] and x["old_ok"] and x["strategy"] not in KEYS
    ]
    asked[max(nonfinal, key=lambda t: t["sharpe"])["strategy"]].append("all_sharpe")
    selected = [
        dict(**winners[k], reason="|".join(reasons)) for k, reasons in asked.items()
    ]
    write(root / "selected.csv", selected)
    print(
        "paths",
        len(mapped),
        len(plans),
        len(unique),
        sum(x["ok"] for x in winners.values()),
        "old lower and eligible both",
        sum(x["ok"] * x["old_ok"] * x["old_lower"] for x in winners.values()),
    )
    print(dict(asked), flush=True)
    return list(asked)


def check_one(k):
    rows = []
    for m, base in executions(ENV["market"]).items():
        for scenario, (year, cap) in SCENES.items():
            engine = replace(base, share=0.01, slip=0.001) if cap else base
            b, audit = replay(k, engine, start=year)
            days = ENV["days"]
            i = next(i for i, d in enumerate(days) if d >= str(year))
            path = np.array([x["nav"] for x in b.daily])
            assert all(x["signal"] >= days[i] for x in b.orders)
            assert np.all(path[: i + 1] == INITIAL)
            name = k + "__" + m + "__" + scenario
            nav = np.r_[INITIAL, path[i:]]
            s = metrics(nav, days[i:], ENV["total"][i:], ENV["price"][i:])
            detail = []
            trading = summarize(b, detail)
            tape(ENV["root"] / (name + "_orders.csv.gz"), b.orders)
            write(ENV["root"] / (name + "_trades.csv"), detail)
            execution = stats(k, m, b)
            row = dict(
                strategy=k,
                case=m,
                variant=scenario,
                **s,
                **trading,
                partial=execution["partial"],
                buys=execution["buys"],
                sells=execution["sells"],
                error=audit["max_error"],
                checked=audit["days"],
            )
            rows.append((row, path))
    return rows


def run(args):
    plans, links = environment(args)
    assert seal(ROOT / "056")[0] == PIN056
    keys = screen(args.root, plans, links)
    rows = []
    curves = {}
    gc.collect()
    gc.freeze()
    with (
        get_context("fork").Pool(2) as pool,
        np.load(ROOT / SRC / "retested.npz") as base,
        np.load(ROOT / "056/curves.npz") as old,
    ):
        for group in pool.imap(check_one, keys):
            for row, path in group:
                k, m, v = row["strategy"], row["case"], row["variant"]
                if v == "normal":
                    assert np.array_equal(path, base[k + "__" + m])
                if k in KEYS:
                    year, cap = SCENES[v]
                    name = f"{k}__{m}__{year}_" + ("cap01_double" if cap else "main")
                    assert np.array_equal(path, old[name]), name
                rows.append(row)
                curves[k + "__" + m + "__" + v] = path
            print("checked", len(rows), k, flush=True)
    assert validate_pairs(rows, keys) == set(SCENES)
    write(args.root / "challenge.csv", rows)
    with (args.root / "challenge.npz").open("xb") as f:
        np.savez_compressed(f, **curves)
    write_json(
        args.root / "review.json",
        dict(keys=keys, source=HASH, control=PIN056, conditions=SCENES, argv=sys.argv),
    )
    print(
        "checked",
        len(rows),
        sum(x["checked"] for x in rows),
        max(x["error"] for x in rows),
    )


if __name__ == "__main__":
    run(config())
