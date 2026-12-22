"""Reproduce cap80 and impose the user's gates before ranking each weekly pool."""

import sys
from pathlib import Path
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view as window
from .common import guard, seal, read, write, dump
from .panel import raw, identify, aligned
from .compare import PIN
from .cn_actions import PIN8
from ..strategies.cap import choose

ARMS = {
    "CSI": ("CSI", "base"),
    "all": ("all", "base"),
    "outside": ("outside", "base"),
    "cash": ("all", "amount"),
    "ma": ("all", "ma"),
    "floor": ("all", "floor"),
    "wait": ("all", "wait"),
    "band": ("all", "band"),
    "cashfloor": ("all", "cashfloor"),
    "setup": ("all", "setup"),
    "allgates": ("all", "allgates"),
    "excash": ("outside", "amount"),
    "exsetup": ("outside", "setup"),
    "exgates": ("outside", "allgates"),
    "incash": ("bridge", "amount"),
    "inband": ("bridge", "band"),
}


def calculate(high, low, c, amount, j):
    def win(x, n):
        return window(x, n)[j + 1 - n]

    ma50 = win(c, 50).mean(1)
    high55 = window(high, 55)[j - 55].max(1)
    tr = np.maximum(high[1:], c[:-1]) - np.minimum(low[1:], c[:-1])
    atr = window(tr, 20)[j - 20].mean(1) / c[j]
    amt = win(amount, 20).mean(1)
    long = np.full(len(j), np.nan)
    enough = j >= 119
    if enough.any():
        long[enough] = window(c, 120)[j[enough] - 119].mean(1)

    def gt(a, b):
        return a > b * (1 + 1e-12)

    vals = dict(
        amt=amt,
        atr=atr,
        enough=enough,
        close50=gt(c[j], ma50),
        maorder=gt(ma50, long),
        lo20=gt(win(low, 20).min(1), long),
        lo10=gt(win(low, 10).min(1), ma50),
        wait=gt(high55, c[j]),
    )
    assert np.all(~vals["lo10"] | vals["close50"])
    return vals


def gates(q):
    f = {k: v for k, v in q.items() if v.dtype == bool}
    f["amount"] = q["amt"] > 5e8
    f["atrmin"] = q["atr"] > 0.03 + 1e-13
    f["atrmax"] = q["atr"] < 0.07 - 1e-13
    f["band"] = f["atrmin"] & f["atrmax"]
    f["ma"] = f["close50"] & f["maorder"]
    f["floor"] = f["ma"] & f["lo20"] & f["lo10"]
    f["cashfloor"] = f["floor"] & f["amount"]
    f["setup"] = f["cashfloor"] & f["wait"]
    f["allgates"] = f["setup"] & f["band"]
    return f


def profile(meta, bars, starts):
    n, k = len(starts), len(meta["names"])
    score = np.full((n, k, 3), np.nan)
    ret = np.full((k, len(meta["days"])), np.nan)
    q = {}
    for col, s in enumerate(meta["names"]):
        if s == "689009.SSE":
            continue
        ts = np.flatnonzero(bars[:, col]["c"])
        if len(ts) < 100:
            continue
        a = bars[ts, col]
        px = np.column_stack([a[key] for key in "ohlc"]) / 100
        result = identify(ts, px, [], starts, a["p"] / 100)
        if result is None:
            continue
        w, j, features, actions, scale = result
        score[w, col] = features
        ret[col] = aligned(len(meta["days"]), ts, px[:, 3], actions)
        values = calculate(*(px[:, i] / scale for i in (1, 2, 3)), a["amt"], j)
        for key, v in values.items():
            if key not in q:
                q[key] = np.zeros((n, k), dtype=v.dtype)
            q[key][w, col] = v
        if col % 1000 == 0:
            print("profile", col)
    return score, ret, q


def run(root, rawroot, ranked, study):
    guard(root)
    assert seal(ranked) == PIN and seal(study) == PIN8
    meta, bars = raw(rawroot)
    names = np.asarray(meta["names"])
    ix = {s: i for i, s in enumerate(names)}
    with np.load(ranked / "WIDE.npz") as z:
        assert list(z["days"]) == meta["days"] and np.array_equal(names, z["names"])
        starts = z["starts"]
        eligible = {g: z[g + "_eligible"] for g in ["all", "bridge", "outside"]}
        pick = {g: z[g + "_pick"] for g in eligible}
        vol = z["vol"]
    score, ret, q = profile(meta, bars, starts)
    assert np.array_equal(vol, score[:, :, 0], equal_nan=True)
    f = gates(q)
    eligible["CSI"] = np.zeros_like(eligible["all"])
    sizes = {}
    orig = {}
    for x in read(study / "choices.csv"):
        if x["universe"] == "CSI":
            sizes[x["week"]] = int(x["size"])
            orig[x["week"]] = np.array([ix[s] for s in x["selected"].split(",")])
    np.savez_compressed(root / "features.npz", **q)
    rows = []
    for i, t in enumerate(starts):
        day = meta["days"][t]
        base = orig[day]
        for arm, (pool, gate) in ARMS.items():
            if arm == "CSI":
                ids = base
                count = sizes[day]
            else:
                mask = eligible[pool][i]
                ids = np.flatnonzero(mask if gate == "base" else mask & f[gate][i])
                count = len(ids)
                if count >= 10:
                    take, *_ = choose(score[i, ids], ret[ids, t - 60 : t])
                    ids = ids[take]
                if gate == "base":
                    assert np.array_equal(ids, pick[pool][i])
            rows.append(
                dict(
                    universe=arm,
                    week=day,
                    asof=meta["days"][t - 1],
                    size=count,
                    selected=",".join(names[ids]),
                    slots=len(ids),
                    overlap=len(set(ids) & set(base)),
                    inside=int(eligible["bridge"][i, ids].sum()),
                )
            )
    write(root / "choices.csv", rows)
    counts = []
    for label, mask in {
        **{k: eligible[k] for k in ("all", "bridge", "outside")},
        **{
            "pick_" + k: np.zeros_like(eligible["all"])
            for k in ("CSI", "all", "outside")
        },
    }.items():
        if label.startswith("pick_"):
            g = label[5:]
            for i, t in enumerate(starts):
                ids = orig[meta["days"][t]] if g == "CSI" else pick[g][i]
                mask[i, ids] = True
        v = dict(
            group=label,
            n=int(mask.sum()),
            median_atr=float(np.median(q["atr"][mask])),
            median_amt=float(np.median(q["amt"][mask])),
        )
        for k, m in f.items():
            v[k] = int(m[mask].sum())
        counts.append(v)
        print("pass", label, v)
    write(root / "filters.csv", counts)
    for arm in ARMS:
        a = [r for r in rows if r["universe"] == arm]
        print(
            arm,
            len(a),
            round(np.mean([r["slots"] for r in a]), 2),
            sum(r["slots"] == 0 for r in a),
            sum(r["slots"] == 10 for r in a),
        )
    dump(root / "arms.json", ARMS)
    print("unique", len({s for r in rows for s in r["selected"].split(",") if s}))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
