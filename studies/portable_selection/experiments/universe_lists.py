"""Construct a predefined pool family and matched membership ablations."""

from dataclasses import asdict, replace
from pathlib import Path
import sys
import numpy as np
from .common import read, guard, seal, dump, write
from .panel import aligned, raw
from .cn_actions import PIN8
from .compare import PIN
from ..strategies.universe import Universe, rebalance, cycle
from ..strategies.cap import choose

RANK = "d18fa9ad9b62c86c2e2fe04a5505977fa68fa13a90fbcb34d76e5f897bf920a5"
FEATURES = "93481446b2a63b2f020c627d0288318c5b46cbd379cb5587bffb7f0627c521ad"
START = "2019-01-02"


def family():
    u = Universe()
    rules = {
        "F300": u,
        **{f"F{k}": replace(u, limit=k) for k in [200, 250, 350, 500, 800, 1000]},
        "weekly": replace(u, months=0),
        "monthly": replace(u, months=1),
        "quarter": replace(u, months=3),
        "offset": replace(u, offset=3),
        "buffer": replace(u, buffer=True),
        "no_liq": replace(u, keep=1),
        "amount": replace(u, size="a250", keep=1),
        "liq60": replace(u, liquidity="a60"),
        "liq120": replace(u, liquidity="a120"),
        "float60": replace(u, size="f60"),
        "float_now": replace(u, size="now"),
        "total": replace(u, size="total"),
        "total_now": replace(u, size="spot"),
        "observed": replace(u, require_total=True),
        "lag4": replace(u, lag=4),
    }
    check = {
        "CSI": "CSI",
        "all": "all",
        "external": "outside",
        "in_pool": "bridge",
        "nonmember": "outside",
        "refill": "outside",
        "in_pick": "bridge",
        "out_pick": "outside",
    }
    extended = [
        "CSI",
        "all",
        "F200",
        "F250",
        "F300",
        "F350",
        "F500",
        "quarter",
        "no_liq",
    ]
    return rules, check, extended


def feed(storage):
    for id, key in [("002", PIN), ("008", PIN8), ("032", FEATURES), ("033", RANK)]:
        assert seal(storage / id) == key, id
    meta, b = raw(storage / "001")
    with np.load(storage / "002/WIDE.npz") as z:
        base = {
            k: z[k]
            for k in (
                "names",
                "starts",
                "days",
                "all_eligible",
                "outside_eligible",
                "bridge_eligible",
                "all_pick",
                "outside_pick",
            )
        }
    with np.load(storage / "032/ranks.npz") as z:
        features = dict(z)
    with np.load(storage / "033/scores.npz") as z:
        score = z["ranks"]
    names = base["names"]
    assert list(names) == meta["names"]
    ix = {s: j for j, s in enumerate(names)}
    orig = {
        r["week"]: (np.array([ix[s] for s in r["selected"].split(",")]), int(r["size"]))
        for r in read(storage / "008/choices.csv")
        if r["universe"] == "CSI"
    }
    ret = np.full((len(names), len(meta["days"])), np.nan)
    for j in range(len(names)):
        ts = np.flatnonzero(b["c"][:, j])
        if len(ts) < 100:
            continue
        p = b[ts, j]
        c = p["c"] / 100
        ratio = (p["p"][1:] / 100) / c[:-1]
        actions = [(int(t + 1), float(ratio[t])) for t in np.flatnonzero(ratio != 1)]
        ret[j] = aligned(len(meta["days"]), ts, c, actions)
    return base, orig, score, ret, features


def build(root, storage, definitions=family):
    guard(root)
    base, orig, score, ret, values = feed(storage)
    names = base["names"]
    starts, days = base["starts"], base["days"]
    rules, check, long = definitions()
    spec = {k: ["all", "rank"] for k in rules}
    spec.update({k: [v, "control"] for k, v in check.items()})
    arms = {**spec, **{"L_" + k: spec[k] for k in long}}
    assert len(arms) == len(spec) + len(long)
    dump(root / "arms.json", arms)
    dump(root / "spec.json", {k: asdict(v) for k, v in rules.items()})
    saved, seen = {}, {}
    rows, review = [], []
    blank = np.empty(0, int)
    shortlist = {k: [] for k in spec}
    for i, t in enumerate(starts):
        d = days[t]
        eligible = base["all_eligible"][i]
        inside = base["bridge_eligible"][i]
        outside = base["outside_eligible"][i]
        assert np.array_equal(eligible, inside | outside)
        control, ncontrol = orig[d]
        reference = set(control)

        def pick(ids, i=i, t=t):
            if len(ids) <= 10:
                return np.sort(ids)
            assert np.all(score[i, ids] > 0)
            return ids[choose(score[i, ids], ret[ids, t - 60 : t])[0]]

        data = {}
        for g in ("all", "outside"):
            ids = np.flatnonzero(base[g + "_eligible"][i])
            p = pick(ids)
            assert np.array_equal(p, base[g + "_pick"][i]), (d, g)
            data["external" if g == "outside" else g] = (ids, p, len(ids))
        data["CSI"] = (np.flatnonzero(inside), control, ncontrol)
        for name, rule in rules.items():
            start = d if d >= START else ""
            if not start and name not in long:
                continue
            key = cycle(d, rule)
            cold = d == START and (rule.buffer or rule.offset)
            if seen.get(name) != key or cold:
                j = i - rule.lag
                if j < 0:
                    continue
                old = blank if cold else saved.get(name, blank)
                val = {k: v[j] for k, v in values.items()}
                ids = rebalance(base["all_eligible"][j], val, rule, old)
                assert len(ids) == rule.limit, (name, d, len(ids))
                saved[name] = ids
                seen[name] = key
                review.append(
                    dict(
                        universe=name,
                        week=d,
                        asof=days[starts[j] - 1],
                        count=len(ids),
                        retained=len(set(ids) & set(old)) if len(old) else "",
                        members=",".join(names[ids]),
                    )
                )
            ids = saved[name]
            tradable = ids[eligible[ids]]
            data[name] = (tradable, pick(tradable), len(tradable))
        if d >= START and "refill" in check:
            main, chosen, _ = data["F300"]
            if seen.get("refill") != cycle(d, rules["F300"]):
                val = {k: v[i] for k, v in values.items()}
                ids = rebalance(eligible, val, replace(rules["F300"], limit=len(names)))
                ext = ids[outside[ids]]
                saved["refill"] = np.sort(ext[np.argsort(val["f250"][ext])[:300]])
                assert len(saved["refill"]) == 300
                seen["refill"] = cycle(d, rules["F300"])
            refill = saved["refill"]
            for key, ids in [
                ("in_pool", main[inside[main]]),
                ("nonmember", main[outside[main]]),
                ("refill", refill[outside[refill]]),
                ("in_pick", chosen[inside[chosen]]),
                ("out_pick", chosen[outside[chosen]]),
            ]:
                data[key] = (ids, pick(ids), len(ids))
            assert set(data["in_pick"][1]) | set(data["out_pick"][1]) == set(chosen)
        for label in arms:
            g = label.removeprefix("L_")
            ids, x, n = (
                data[g] if d >= START or label.startswith("L_") else (blank, blank, 0)
            )
            if not label.startswith("L_") and d >= START:
                shortlist[g].append(
                    (
                        n,
                        len(ids),
                        int(inside[ids].sum()),
                        len(x),
                        int(inside[x].sum()),
                        len(set(x) & reference),
                    )
                )
            rows.append(
                dict(
                    universe=label,
                    week=d,
                    asof=days[t - 1],
                    size=n,
                    selected=",".join(names[x]),
                    slots=len(x),
                    overlap=len(set(x) & reference),
                    inside=int(inside[x].sum()),
                    eligible_inside=int(inside[ids].sum()),
                )
            )
    write(root / "choices.csv", rows)
    write(root / "reviews.csv", review)
    for k, array in shortlist.items():
        print(k, np.round(np.mean(array, 0), 2))
    print(
        "schedules",
        len(rows),
        "names",
        len({s for r in rows for s in r["selected"].split(",") if s}),
    )


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
