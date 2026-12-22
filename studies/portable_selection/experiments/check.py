"""Attribute fixed-width baskets to contemporaneous index membership and verify raw labels."""

import sys
from pathlib import Path
from collections import defaultdict
from math import prod
import numpy as np
from .common import guard, dump, write, read, seal, PIT_SHA
from .panel import presence, raw
from .compare import PIN, paired_ci
from .ablation import BASE
from .us_review import review
from studies.manage import digest


def main(root, src, base, ingest, data):
    guard(root)
    assert (
        seal(src) == PIN
        and seal(base) == BASE
        and digest(data / "manifest.json") == PIT_SHA
    )
    review(root, src, data)
    with np.load(src / "WIDE.npz") as z:
        p = dict(z)
    mem = presence(data, "CN", p["days"])
    core = {
        (x["universe"], x["execution"], x["measure"]): x
        for x in read(base / "summary.csv")
        if x["period"] == "full"
    }
    meta, rawbars = raw(ingest)
    assert meta["days"] == p["days"].tolist() and meta["names"] == p["names"].tolist()
    original = {(x["universe"], x["week"]): x for x in read(base / "picks.csv")}
    windows = defaultdict(list)
    tested = 0
    worst = 0
    sections = []
    for i, t in enumerate(p["starts"]):
        week = p["days"][t]
        labels = np.isin(p["names"], list(mem[t]))
        assert np.all(~labels[p["outside_pick"][i]]) and np.all(
            ~labels[p["exliq_pick"][i]]
        )
        assert set(original["CSI", week]["selected"].split(",")) == set(
            original["bridge", week]["selected"].split(",")
        )
        for key in ("all", "liquid"):
            selected = p[key + "_pick"][i]
            pool = p[key + "_eligible"][i]
            chosen = np.zeros(len(labels), bool)
            chosen[selected] = True
            assert chosen.sum() == 10
            for kind, measure in enumerate(("open20", "open60", "break20")):
                length = 60 if kind == 1 else 20
                end = p["nxt"][i] - 1 if kind == 2 else t
                if end + length > len(mem):
                    continue
                returns = p["returns"][kind, i]
                when = p["breakout"][i] if kind == 2 else np.full(len(labels), t)
                for code, mech in enumerate(("auction", "guard02"), 1):
                    ok = (p["flags"][kind, i] >= code) & pool
                    tested_seats = ok & chosen
                    if code == 1 and i % 7 == 0:
                        for j in np.flatnonzero(tested_seats):
                            k = when[j]
                            path = rawbars[k : k + length, j]
                            assert path[0]["o"] > 0 and len(path) == length
                            value = (
                                path[0]["c"]
                                / path[0]["o"]
                                * prod(q["c"] / q["p"] for q in path[1:] if q["c"])
                                - 1
                            )
                            worst = max(worst, abs(value - returns[j]))
                            assert abs(value - returns[j]) < 1e-10
                            tested += 1
                    counts = np.zeros(2, int)
                    own = np.zeros(2)
                    vs = np.zeros(2)
                    for entry in np.unique(when[tested_seats]):
                        peers = ok & (when == entry)
                        if kind == 2:
                            peers &= ~chosen
                        if not peers.any():
                            continue
                        for k, member in enumerate((labels, ~labels)):
                            same = tested_seats & (when == entry) & member
                            n = int(same.sum())
                            if n:
                                counts[k] += n
                                own[k] += float(returns[same].sum())
                                vs[k] += float(returns[peers].mean()) * n
                    weights = counts if kind == 2 else counts / max(1, counts.sum())
                    windows[key, mech, measure].append(
                        (
                            weights,
                            own / np.maximum(1, counts),
                            vs / np.maximum(1, counts),
                            counts,
                        )
                    )
    for (key, mech, measure), records in windows.items():
        weights, own, vs, counts = [np.stack(col) for col in zip(*records, strict=True)]
        diff = own - vs
        overall = np.average(diff, weights=weights)
        assert abs(overall - float(core[key, mech, measure]["adv"])) < 1e-10
        for k, side in enumerate(("inside", "outside")):
            w = weights[:, k]
            lo, hi = paired_ci(diff[:, k], w, 13)
            avg = np.average(diff[:, k], weights=w)
            share = w.sum() / weights.sum()
            sections.append(
                dict(
                    universe=key,
                    execution=mech,
                    measure=measure,
                    source=side,
                    available=int(counts[:, k].sum()),
                    share=share,
                    own=np.average(own[:, k], weights=w),
                    base=np.average(vs[:, k], weights=w),
                    adv=avg,
                    lo=lo,
                    hi=hi,
                    contribution=share * avg,
                    combined=overall,
                )
            )
    assert len(sections) == 24
    write(root / "by_member.csv", sections)
    dump(
        root / "audit.json",
        dict(
            panels=PIN,
            baseline=BASE,
            price_checks=tested,
            max_error=worst,
            bridge_weeks=len(p["starts"]),
            decompositions=len(sections) // 2,
        ),
    )
    print("checked", len(p["starts"]), tested, worst)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
