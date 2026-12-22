"""Rank paired market-cap screens with a shared start and observed-coverage controls."""

import sys
from pathlib import Path
import numpy as np
from .common import guard, seal, read, write, dump
from .panel import raw, identify, aligned
from .compare import PIN
from .screen import ARMS, gates, choose
from .screen_data import PICK_PIN

MARKET = "8eb3c7c653ff9981b568a8301928da24046865decb85ee27e3f2f6763e1afc02"
BASE = ("CSI", "all", "cash", "setup", "allgates")
SCOPES = {
    **{g: ARMS[g] for g in BASE},
    "known": ("all", "known"),
    "knowncash": ("all", "knowncash"),
    "knownsetup": ("all", "knownsetup"),
    "knowngates": ("all", "knowngates"),
    "size": ("all", "big"),
    "sizecash": ("all", "bigcash"),
    "sizesetup": ("all", "bigsetup"),
    "sizegates": ("all", "biggates"),
    "exsizecash": ("outside", "bigcash"),
    "exsizegates": ("outside", "biggates"),
    "admitcash": ("all", "includecash"),
    "admitgates": ("all", "includegates"),
    "admitsize": ("all", "include"),
}


def compute(root, storage, market):
    guard(root)
    assert (
        seal(market) == MARKET
        and seal(storage / "002") == PIN
        and seal(storage / "017") == PICK_PIN
    )
    meta, bars = raw(storage / "001")
    names = np.asarray(meta["names"])
    with np.load(storage / "002/WIDE.npz") as z:
        starts = z["starts"]
        eligible = {g: z[g + "_eligible"] for g in ("all", "bridge", "outside")}
        vol = z["vol"]
    with np.load(market / "market.npz") as z:
        cap = z["cap"]
    data = {(r["week"], r["universe"]): r for r in read(storage / "017/choices.csv")}
    score = np.full((*cap.shape, 3), np.nan)
    ret = np.full((len(names), len(meta["days"])), np.nan)
    for k in range(len(names)):
        if not eligible["all"][:, k].any():
            continue
        ts = np.flatnonzero(bars[:, k]["c"])
        a = bars[ts, k]
        px = np.column_stack([a[key] for key in "ohlc"]) / 100
        w, j, features, actions, scale = identify(ts, px, [], starts, a["p"] / 100)
        score[w, k] = features
        ret[k] = aligned(len(meta["days"]), ts, px[:, 3], actions)
        if k % 1000 == 0:
            print("scores", k)
    del a, bars
    known = cap > 0
    assert np.array_equal(score[:, :, 0][known], vol[known])
    del vol
    with np.load(storage / "017/features.npz") as z:
        f = gates(dict(z))
    for group, x in [
        ("known", known),
        ("big", cap > 2e10),
        ("include", (cap > 2e10) | ~known),
    ]:
        f[group] = x
        for name, g in [("cash", "amount"), ("setup", "setup"), ("gates", "allgates")]:
            f[group + name] = x & f[g]
    rows = []
    assert meta["days"][starts[52]] == "2018-01-08"
    for i, t in enumerate(starts):
        d = meta["days"][t]
        original = set(data[d, "CSI"]["selected"].split(","))
        for arm, (scope, gate) in SCOPES.items():
            if i >= 52 and arm in BASE:
                rows.append(data[d, arm].copy())
                continue
            ids = (
                np.flatnonzero(eligible[scope][i] & f[gate][i])
                if i >= 52
                else np.empty(0, int)
            )
            n = len(ids)
            if n >= 10:
                take, *_ = choose(score[i, ids], ret[ids, t - 60 : t])
                ids = ids[take]
            rows.append(
                dict(
                    universe=arm,
                    week=d,
                    asof=meta["days"][t - 1],
                    size=n,
                    selected=",".join(names[ids]),
                    slots=len(ids),
                    overlap=len(set(names[ids]) & original),
                    inside=int(eligible["bridge"][i, ids].sum()),
                )
            )
    write(root / "choices.csv", rows)
    dump(root / "arms.json", SCOPES)
    for arm in SCOPES:
        a = [
            int(x["slots"])
            for x in rows
            if x["week"] >= "2018"
            and x["universe"] == arm
            and x["week"] >= "2018-01-08"
        ]
        assert len(a) == 446
        print(arm, round(np.mean(a), 3), a.count(10), a.count(0))
    print("unique", len({s for r in rows for s in r["selected"].split(",") if s}))


if __name__ == "__main__":
    compute(*map(Path, sys.argv[1:]))
