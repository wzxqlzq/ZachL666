"""Historical selection check, trade matching and descriptive acceleration groups."""

from statistics import mean, median
from settings import OUT, specs, read, write
import numpy as np


def get(name):
    return read(OUT / (name + ".csv"))


def stats(group):
    closed = [q for q in group if q["exit"]]
    n = len(closed)
    res = dict(
        entries=len(group),
        closed=n,
        **{"open": len(group) - n},
        mean_weight=mean(float(q["weight"]) for q in closed) if n else "",
        win=100 * mean(float(q["pnl"]) > 0 for q in closed) if n else "",
        mean_net=mean(float(q["net_pct"]) for q in closed) if n else "",
        median_net=median(float(q["net_pct"]) for q in closed) if n else "",
        pnl=sum(float(q["pnl"]) for q in closed),
    )
    for i in (30, 50, 100):
        n1 = sum(bool(q[f"day{i}"]) for q in closed)
        res[f"peak{i}"] = n1
        res[f"peak{i}pct"] = 100 * n1 / n if n else ""
    return res


def run():
    comparison = {(q["key"], q["period"]): q for q in get("comparison")}

    def pre(k):
        a = comparison[k, "pre"]
        return float(a["dd"]) < -25, -float(a["rate"]), -float(a["sharpe"]), k

    sort = sorted(list(specs)[1:], key=pre)
    print("2017-21 priority", sort)
    gates = {q["key"]: q for q in get("gate")}
    results = []
    signals = []
    groups = []
    pairs = []
    trades = get("trade_details")
    details = {(r["week"], r["symbol"]): r for r in get("cases_candidates")}
    weekly = get("cases_weekly")
    stress = {q["key"]: q for q in get("stress") if q["period"] == "post"}
    restart = {q["key"]: q for q in get("restart")}
    windows = [r for r in get("windows") if r["period"] == "post" and r["n"] == "756"]
    base = "R4_long"
    by_key = {}
    for k in specs:
        name = k
        a = comparison[k, "pre"]
        b = comparison[k, "post"]
        c = comparison[k, "all"]
        z = [int(r["changed"]) for r in weekly if r["key"] == k and r["week"] >= "2022"]
        assert len(z) == 253
        results.append(
            dict(
                key=name,
                priority=sort.index(k) + 1 if k in sort else "",
                pre_dd=a["dd"],
                pre_rate=a["rate"],
                pre=a["sharpe"],
                full=c["sharpe"],
                post=b["sharpe"],
                full_dd=c["dd"],
                post_dd=b["dd"],
                hits_full=c["hits"],
                hits_post=b["hits"],
                rate_full=c["rate"],
                rate_post=b["rate"],
                passed=gates[k]["passed"],
                beats=sum(float(q[k]) > float(q[base]) for q in windows),
                restart=restart[k]["sharpe"],
                exclude=stress[k]["sharpe"],
                omit=stress[k]["symbol"],
                no2024=b["no2024"],
                weeks=sum(x > 0 for x in z),
                changes=sum(z),
                mean_change=mean(z),
            )
        )
        by_key[k] = {}
        for r in trades:
            if r["key"] != k:
                continue
            f = details[r["week"], r["symbol"]]
            state = (
                "decel"
                if float(f["acc20"]) <= 0
                else (
                    "bothpos"
                    if float(f["prior60"]) > 0
                    else ("turn" if float(f["recent"]) > 0 else "neg")
                )
            )
            record = dict(
                **r,
                state=state,
                recent_bp=1e4 * float(f["recent"]),
                old_bp=1e4 * float(f["prior60"]),
                acc_bp=1e4 * float(f["acc20"]),
                acc_rank=f["rank_acc20"],
            )
            signals.append(record)
            if record["entry"] >= "2022":
                by_key[k][r["symbol"], r["entry"]] = record
        for period in ("pre", "post", "all"):
            selected = [
                r
                for r in signals
                if r["key"] == k
                and (period == "all" or (period == "pre") == (r["entry"] < "2022"))
            ]
            for state in ["accel", "decel", "bothpos", "turn", "neg"]:
                group = [
                    q
                    for q in selected
                    if q["state"] == state
                    or (state == "accel" and q["state"] != "decel")
                ]
                groups.append(dict(key=k, period=period, state=state, **stats(group)))
    for k in list(specs)[1:]:
        for ref in [base, "M4"] if k == "A4" else [base]:
            target = by_key[k]
            original = by_key[ref]
            for side, chosen, other, same in [
                ("matched", target, original, True),
                ("new", target, original, False),
                ("missed", original, target, False),
            ]:
                group = [v for p, v in chosen.items() if (p in other) == same]
                pairs.append(dict(key=k, reference=ref, side=side, **stats(group)))
    write("selection.csv", results)
    write("signal_details.csv", signals)
    write("accel_groups.csv", groups)
    write("paired.csv", pairs)
    # Re-sample whole 3-month blocks of buys, using identical calendar draws across accounts.
    months = [r["day"][:7] for r in get("monthly") if r["day"] >= "2022"]
    assert len(months) == 60
    counts = np.zeros((len(months), len(specs), 4))
    for i, k in enumerate(specs):
        for q in by_key[k].values():
            if q["exit"]:
                counts[months.index(q["entry"][:7]), i] += np.array(
                    [1] + [int(bool(q[f"day{v}"])) for v in [30, 50, 100]]
                )
    rng = np.random.default_rng(728)
    idx = rng.integers(0, 60, size=(10000, 20))
    blocks = counts + np.roll(counts, -1, axis=0) + np.roll(counts, -2, axis=0)
    sim = np.stack([blocks[block].sum(axis=1) for block in np.split(idx, 20)]).reshape(
        -1, len(specs), 4
    )
    assert sim[:, :, 0].min() > 0
    pct = 100 * sim[:, :, 1:] / sim[:, :, :1]
    spread = []
    for j, level in enumerate([30, 50, 100]):
        for i, k in enumerate(specs):
            if k == base:
                continue
            lo, mid, hi = np.quantile(pct[:, i, j] - pct[:, 0, j], [0.025, 0.5, 0.975])
            fld = f"peak{level}pct"
            spread.append(
                dict(
                    key=k,
                    threshold=level,
                    delta=float(comparison[k, "post"][fld])
                    - float(comparison[base, "post"][fld]),
                    lo=lo,
                    mid=mid,
                    hi=hi,
                )
            )
    write("hit_delta.csv", spread)


if __name__ == "__main__":
    run()
