"""Matched stock-week returns with equal weight per matched constituent then week."""

from collections import defaultdict
from pathlib import Path
import sys
import numpy as np
from .common import guard, seal, read, write
from .compare import PIN, paired_ci
from .screen import gates
from .screen_data import PICK_PIN
from .screen_cap import MARKET


def match(y, j, control, binid):
    n = binid.max() + 1
    count = np.bincount(binid[control], minlength=n)
    total = np.bincount(binid[control], weights=y[control], minlength=n)
    return (total / np.maximum(count, 1))[binid[j]], count[binid[j]] > 0


def analyze(root, storage, market):
    guard(root)
    assert (
        seal(storage / "002") == PIN
        and seal(storage / "017") == PICK_PIN
        and seal(market) == MARKET
    )
    with np.load(storage / "002/WIDE.npz") as z:
        eligible = z["all_eligible"]
        inside = z["bridge_eligible"]
        entry = z["flags"][0].copy()
        ret = z["returns"][0].copy()
        starts = z["starts"]
        dates = z["days"]
        names = z["names"]
    ix = {s: i for i, s in enumerate(names)}
    original = {
        r["week"]: [ix[s] for s in r["selected"].split(",")]
        for r in read(storage / "017/choices.csv")
        if r["universe"] == "CSI"
    }
    with np.load(market / "market.npz") as z:
        cap = z["cap"]
    with np.load(storage / "017/features.npz") as z:
        q = dict(z)
    f = gates(q)
    detailed = []
    grouped = defaultdict(list)
    for i, t in enumerate(starts):
        if i < 52 or t + 20 > len(dates):
            continue
        day = str(dates[t])
        picks = np.zeros(len(names), bool)
        picks[original[day]] = True
        amt = np.floor(2 * np.log2(np.maximum(1, q["amt"][i]))).astype(int)
        size = np.floor(2 * np.log2(np.maximum(1, cap[i]))).astype(int)
        atr = np.floor(q["atr"][i] / 0.005).astype(int)
        state = 4 * f["ma"][i] + 2 * f["floor"][i] + f["wait"][i]

        def codes(*cols):
            out = np.zeros(len(cols[0]), int)
            for item in cols:
                out = out * (item.max() + 1) + item
            return np.unique(out, return_inverse=True)[1]

        strata = {
            "any": amt * 0,
            "amount": codes(amt),
            "size": codes(size),
            "both": codes(amt, size),
            "traits": codes(amt, size, atr, state),
        }
        for name, code in [("auction", 1), ("guard02", 2)]:
            ok = eligible[i] & (entry[i] >= code) & (cap[i] > 0) & f["enough"][i]
            assert np.isfinite(ret[i, ok]).all()
            control = ok & ~inside[i]
            for label, anchors in [
                ("index", ok & inside[i]),
                ("cap80", ok & inside[i] & picks),
            ]:
                j = np.flatnonzero(anchors)
                y = ret[i]
                matches = {k: match(y, j, control, ids) for k, ids in strata.items()}
                for k, (bench, valid) in matches.items():
                    for mode, v in [
                        ("available", valid),
                        ("same", matches["traits"][1]),
                    ]:
                        assert not np.any(v & ~valid)

                        def s(a, v=v):
                            return float(a[v].mean()) if v.any() else 0.0

                        row = dict(
                            day=day,
                            case=name,
                            group=label,
                            match=k,
                            sample=mode,
                            eligible=len(j),
                            n=int(v.sum()),
                            stock=s(y[j]),
                            peer=s(bench),
                        )
                        detailed.append(row)
                        grouped[name, label, k, mode].append(row)
    rows = []
    for (name, label, k, mode), panel in grouped.items():
        obs = [r for r in panel if r["n"]]
        diff = [r["stock"] - r["peer"] for r in panel]
        weights = [int(r["n"] > 0) for r in panel]
        lo, hi = paired_ci(diff, weights, 13)
        a, b = (np.mean([r[c] for r in obs]) for c in ("stock", "peer"))
        row = dict(
            case=name,
            group=label,
            match=k,
            sample=mode,
            weeks=len(obs),
            n=sum(r["n"] for r in panel),
            coverage=sum(r["n"] for r in panel) / sum(r["eligible"] for r in panel),
            stock=a,
            peer=b,
            diff=a - b,
            lo=lo,
            hi=hi,
        )
        rows.append(row)
        if mode == "available":
            print(
                name,
                label,
                k,
                round(row["coverage"], 3),
                *(round(v * 100, 3) for v in (a - b, lo, hi)),
            )
    write(root / "matching.csv", rows)
    write(root / "weekly.csv", detailed)


if __name__ == "__main__":
    analyze(*map(Path, sys.argv[1:]))
