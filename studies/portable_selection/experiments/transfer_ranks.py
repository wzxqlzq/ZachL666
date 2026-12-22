"""One-at-a-time cap80 perturbations applied identically to two frozen universes."""

from dataclasses import asdict, dataclass
from pathlib import Path
import sys

import numpy as np

from ..strategies.cap import _correlations, choose, select_points
from .common import dump, guard, read, seal, write
from .universe_lists import feed
from .universe_quality import BOOK


@dataclass(frozen=True)
class Ranking:
    atr: int = 10
    correlation: float = 0.8
    slots: int = 10


VARIANTS = {
    "ref": Ranking(),
    "atr8": Ranking(atr=8),
    "atr12": Ranking(atr=12),
    "corr70": Ranking(correlation=0.7),
    "corr90": Ranking(correlation=0.9),
    "n8": Ranking(slots=8),
    "n12": Ranking(slots=12),
    "atr0": Ranking(atr=0),
}
SCOPES = {"CSI": "CSI", "F300": "all"}


def vary_shortlist(order, returns, rule):
    """Follow cap80's stable top-30 and least-correlated fallback with new limits."""
    short = order[:30]
    if len(short) < rule.slots:
        raise ValueError("Weekly eligible set cannot fill the specified seats")
    corr = _correlations(returns[short])
    available = np.ones(len(short), dtype=bool)
    worst = np.full(len(short), -1.0)
    picks = []
    relaxed = 0
    for _ in range(rule.slots):
        candidates = np.flatnonzero(available & (worst <= rule.correlation))
        if len(candidates):
            winner = candidates[0]
        else:
            winner = np.argmin(np.where(available, worst, np.inf))
            relaxed += 1
        picks.append(winner)
        available[winner] = False
        worst = np.maximum(worst, corr[:, winner])
    return short[picks], relaxed


def variants(scores, returns):
    """Re-rank the cached ordinal features inside this week's eligible set."""
    pick, order, points, fallback = choose(scores, returns)
    atr_rank = np.argsort(np.argsort(scores[:, 0], kind="stable"), kind="stable") + 1
    out = {"ref": (pick, fallback)}
    for key, rule in VARIANTS.items():
        if key == "ref":
            continue
        if rule.atr != 10:
            changed = points + (rule.atr - 10) * atr_rank
            chosen, _, _, relaxed = select_points(changed, returns)
            out[key] = chosen, relaxed
        else:
            out[key] = vary_shortlist(order, returns, rule)
    assert np.array_equal(out["n8"][0], pick[:8])
    assert np.array_equal(out["n12"][0][:10], pick)
    return out


def build(root, storage):
    guard(root)
    book = storage / "034"
    assert seal(book) == BOOK
    base, orig, score, ret, _ = feed(storage)
    names, days, starts = base["names"], base["days"], base["starts"]
    index = {s: i for i, s in enumerate(names)}
    reviews = {
        x["week"]: x for x in read(book / "reviews.csv") if x["universe"] == "F300"
    }
    refs = {
        (x["universe"][2:], x["week"]): x
        for x in read(book / "choices.csv")
        if x["universe"] in ("L_CSI", "L_F300")
    }
    assert len(starts) == 498 and days[starts[0]] == "2017-01-03"
    assert len(refs) == 2 * len(starts) and len(reviews) == 20
    assert set(reviews) <= set(days[starts]) and days[starts[0]] in reviews
    arms = {
        f"{pool}_{key}": [scope, key]
        for pool, scope in SCOPES.items()
        for key in VARIANTS
    }
    dump(root / "spec.json", {k: asdict(v) for k, v in VARIANTS.items()})
    rows, checks = [], []
    held = np.empty(0, dtype=int)
    for i, t in enumerate(starts):
        d, asof = days[t], days[t - 1]
        if d in reviews:
            review = reviews[d]
            assert review["asof"] == asof < d
            held = np.array([index[s] for s in review["members"].split(",")])
            assert len(held) == 300 and np.all(np.diff(held) > 0)
        inside = base["bridge_eligible"][i]
        eligible = base["all_eligible"][i]
        pools = {"CSI": np.flatnonzero(inside), "F300": held[eligible[held]]}
        original = set(orig[d][0])
        for pool, ids in pools.items():
            assert t >= 60 and np.all(score[i, ids] > 0) and eligible[ids].all()
            picks = variants(score[i, ids], ret[ids, t - 60 : t])
            reference = refs[pool, d]
            assert asof == reference["asof"] < d
            expected = reference["selected"].split(",")
            current = names[ids[picks["ref"][0]]].tolist()
            checks.append(
                dict(
                    pool=pool,
                    week=d,
                    size=len(ids),
                    archived_size=int(reference["size"]),
                    size_gap=len(ids) - int(reference["size"]),
                    exact_order=int(current == expected),
                    same_set=int(set(current) == set(expected)),
                    missing=",".join(sorted(set(expected) - set(current))),
                    added=",".join(sorted(set(current) - set(expected))),
                )
            )
            ref_set = set(ids[picks["ref"][0]])
            for key, (positions, relaxed) in picks.items():
                x = ids[positions]
                assert len(set(x)) == len(x) == VARIANTS[key].slots
                rows.append(
                    dict(
                        universe=f"{pool}_{key}",
                        week=d,
                        asof=asof,
                        size=len(ids),
                        selected=",".join(names[x]),
                        slots=len(x),
                        overlap=len(set(x) & original),
                        inside=int(inside[x].sum()),
                        eligible_inside=int(inside[ids].sum()),
                        own_overlap=len(set(x) & ref_set),
                        relaxed=relaxed,
                    )
                )
    write(root / "reference_checks.csv", checks)
    for pool in SCOPES:
        audit = [x for x in checks if x["pool"] == pool]
        print(
            pool,
            "same set, same order, size differences, weeks",
            sum(x["same_set"] for x in audit),
            sum(x["exact_order"] for x in audit),
            sum(x["size_gap"] != 0 for x in audit),
            len(audit),
        )
    assert all(x["same_set"] for x in checks), "See reference_checks.csv"
    assert all(x["size_gap"] == 0 for x in checks if x["pool"] == "F300")
    assert len(rows) == len(arms) * len(starts)
    dump(root / "arms.json", arms)
    write(root / "choices.csv", rows)
    print("weekly lists, arms", len(rows), len(arms))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
