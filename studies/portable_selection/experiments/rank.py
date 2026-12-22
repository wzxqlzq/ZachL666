"""Map one cap80 core to distinct dated markets, before observing the labels."""

import sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from studies.manage import digest
from ..strategies.cap import choose
from .common import guard, PIT_SHA, LIMIT, archive, dump, write
from .panel import build, raw, SOURCE


def groups(p, area, i, t):
    valid = np.isfinite(p.scores[i, :, 0])
    member = np.isin(p.names, list(p.member[t]))
    alive = np.array([not p.ends.get(s) or p.ends[s] > p.days[t] for s in p.names])
    if area != "WIDE":
        return {area: np.flatnonzero(valid & member & alive)}
    ok = valid & alive & ~p.st[i]

    def liquid(mask):
        a = np.flatnonzero(mask & (p.liquidity[i] > 0))
        assert len(a) >= 300
        return np.sort(a[np.argsort(-p.liquidity[i, a], kind="stable")[:300]])

    return {
        "bridge": np.flatnonzero(ok & member),
        "all": np.flatnonzero(ok),
        "outside": np.flatnonzero(ok & ~member),
        "liquid": liquid(ok),
        "exliq": liquid(ok & ~member),
    }


def select(root, p, area, reference, rank):
    rows = []
    paths = defaultdict(list)
    prev = {}
    matches = 0
    for i, t in enumerate(p.starts):
        d = p.days[t]
        if d > LIMIT and area != "CSI":
            break
        for universe, ix in groups(p, area, i, t).items():
            pick, order, points, fallback = choose(
                p.scores[i, ix], p.ret[ix, t - 60 : t]
            )
            picked = p.names[ix[pick]].tolist()
            assert len(set(picked)) == 10
            names = set(picked)
            if universe == "CSI":
                r = reference[i]
                assert (r["effective"], r["as_of"]) == (d, p.days[t - 1])
                baseline = set(r["symbols"].split(","))
                assert names == baseline, (d, sorted(names ^ baseline))

                def actual(j, ix=ix, points=points):
                    return (p.names[ix[j]], int(points[j]))

                observed = [actual(j) for j in order[:40]]
                assert observed == rank[d], (
                    d,
                    [(a, b) for a, b in zip(observed, rank[d], strict=True) if a != b][
                        :4
                    ],
                )
                matches += 1
            if d > LIMIT:
                continue
            k = universe
            paths[k].append((ix, ix[pick], ix[order[:30]]))
            rows.append(
                dict(
                    universe=k,
                    week=d,
                    asof=p.days[t - 1],
                    size=len(ix),
                    selected=",".join(picked),
                    rank10=",".join(p.names[ix[order[:10]]]),
                    relaxed=fallback,
                    retained=len(names & prev[k]) if i else "",
                    atr=np.mean(p.scores[i, ix[pick], 0]),
                    universe_atr=np.mean(p.scores[i, ix, 0]),
                    original_overlap=len(
                        names & set(reference[i]["symbols"].split(","))
                    )
                    if p.market == "CN"
                    else "",
                )
            )
            prev[k] = names
    if area == "CSI":
        assert matches == 510
        print("replicated", matches, "all top-40 and all selections")
    write(root / (area + "_choices.csv"), rows)
    payload = {
        key: getattr(p, key)
        for key in (
            "starts",
            "nxt",
            "days",
            "names",
            "flags",
            "returns",
            "breakout",
            "stale",
            "stopped",
        )
    }
    payload["vol"] = p.scores[:, :, 0]
    for key, items in paths.items():
        eligible = np.zeros((len(items), len(p.names)), bool)
        for i, x in enumerate(items):
            eligible[i, x[0]] = True
        payload[key + "_eligible"] = eligible
        payload[key + "_pick"] = np.array([x[1] for x in items])
        payload[key + "_top"] = np.array([x[2] for x in items])
    np.savez_compressed(root / (area + ".npz"), **payload)
    return list(paths)


def main(root, data, src, ref):
    guard(root)
    assert digest(data / "manifest.json") == PIT_SHA
    reference, top = archive(ref)
    rank = defaultdict(list)
    for x in top:
        rank[x["date"]].append((x["symbol"], int(x["score"])))
    meta, bars = raw(src)
    versions = {}
    for area in ("CSI", "NDX", "WIDE"):
        p = build(data, area, meta, bars)
        versions[area] = select(root, p, area, reference, rank)
        print("frozen", area, versions[area])
        del p
    dump(root / "panels.json", dict(upstream=SOURCE, sets=versions, market=PIT_SHA))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
