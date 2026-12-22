"""Condition on identical investable names, change the reference set for scoring."""

import sys
from pathlib import Path
import numpy as np
from .universe_lists import START, feed
from .universe_quality import BOOK
from .common import guard, seal, read, write, dump
from ..strategies.cap import choose, select_points


def main(root, storage, start=START):
    guard(root)
    assert seal(storage / "034") == BOOK
    base, orig, score, ret, _ = feed(storage)
    rows = read(storage / "034/choices.csv")
    expected = {
        (r["universe"], r["week"]): set(r["selected"].split(","))
        for r in rows
        if r["selected"]
    }
    reviews = {
        r["week"]: r["members"].split(",")
        for r in read(storage / "034/reviews.csv")
        if r["universe"] == "F300"
    }
    areas = {
        "all": "all",
        "CSI": "CSI",
        "bridge": "bridge",
        "F300": "all",
        "in_pool": "bridge",
        "in_pick": "bridge",
        "post_all": "bridge",
        "post_csi": "bridge",
        "market_C": "bridge",
        "market_F": "all",
        "market_I": "bridge",
        "csi_I": "bridge",
        "float_I": "bridge",
    }
    dump(root / "arms.json", {a: [b, "test"] for a, b in areas.items()})
    names = base["names"]
    idx = {s: j for j, s in enumerate(names)}
    days = base["days"]
    rows = []
    diffs = []
    for i, t in enumerate(base["starts"]):
        d = days[t]
        if d in reviews:
            held = np.array([idx[x] for x in reviews[d]])
        if d < start:
            for a in areas:
                rows.append(
                    dict(
                        universe=a,
                        week=d,
                        asof=days[t - 1],
                        size=0,
                        selected="",
                        slots=0,
                        overlap=0,
                        inside=0,
                    )
                )
            continue
        intact = base["all_eligible"][i]
        mem = base["bridge_eligible"][i]
        available = {
            "all": np.flatnonzero(intact),
            "bridge": np.flatnonzero(mem),
            "F300": held[intact[held]],
            "in_pool": held[(mem & intact)[held]],
        }
        targets = {}
        values = {}
        r = ret[:, t - 60 : t]
        for key, ids in available.items():
            assert np.all(np.diff(ids) > 0)
            ids_pick, _, p, _ = choose(score[i, ids], r[ids])
            targets[key] = (ids[ids_pick], len(ids))
            fill = np.zeros(len(names), int)
            fill[ids] = p
            values[key] = fill
        targets["CSI"] = orig[d]
        for key, source, scope in [
            ("post_all", "all", "bridge"),
            ("in_pick", "F300", "bridge"),
            ("post_csi", "bridge", "F300"),
        ]:
            picks = np.intersect1d(targets[source][0], available[scope])
            targets[key] = picks, len(picks)
        for key, source, scope in [
            ("market_C", "all", "bridge"),
            ("market_F", "all", "F300"),
            ("market_I", "all", "in_pool"),
            ("csi_I", "bridge", "in_pool"),
            ("float_I", "F300", "in_pool"),
        ]:
            ids = available[scope]
            p = values[source][ids]
            assert np.all(p > 0)
            targets[key] = (ids[select_points(p, r[ids])[0]], len(ids))
        assert set(targets) == set(areas)
        for a, (pick, n) in targets.items():
            if (a, d) in expected:
                assert set(names[pick]) == expected[a, d], (a, d)
            rows.append(
                dict(
                    universe=a,
                    week=d,
                    asof=days[t - 1],
                    size=n,
                    selected=",".join(names[pick]),
                    slots=len(pick),
                    overlap=len(set(pick) & set(orig[d][0])),
                    inside=int(mem[pick].sum()),
                )
            )
        for a, b in [
            ("bridge", "F300"),
            ("F300", "bridge"),
            ("bridge", "all"),
            ("all", "bridge"),
        ]:
            one = set(targets[a][0]) - set(targets[b][0])
            pool = set(available[b])
            for j in sorted(one):
                diffs.append(
                    dict(
                        week=d,
                        source=a,
                        peer=b,
                        symbol=names[j],
                        reason="rank" if j in pool else "eligibility",
                    )
                )
    write(root / "choices.csv", rows)
    write(root / "differences.csv", diffs)
    for a in areas:
        q = [x for x in rows if x["week"] >= start and x["universe"] == a]
        print(
            a,
            len(q),
            *[
                round(np.mean([x[y] for x in q]), 4)
                for y in ["size", "slots", "overlap"]
            ],
        )


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
