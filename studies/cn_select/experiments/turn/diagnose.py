"""Historical selection check, trade matching and relative strength reversals."""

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
    stress = {
        q["key"]: q
        for q in get("stress")
        if q["period"] == "post" and q["test"] == "overall"
    }
    pair = {
        q["key"]: q
        for q in get("stress")
        if q["period"] == "post" and q["test"] == "pair"
    }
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
                pair=pair[k]["sharpe"],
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
            recent = float(f["recent20"])
            old = float(f["prior60"])
            state = (
                ("turn" if old < 0 else "strong")
                if recent > 0
                else ("weak" if old < 0 else "fade")
            )
            record = dict(
                **r,
                state=state,
                prior60pct=100 * old,
                recent20pct=100 * recent,
                stock20pct=100 * float(f["stock20"]),
                wins20=f["wins20"],
                lowturn=str(f["rank_lowturn"] == "1"),
                n_break=f["observed"],
                held=f["held"],
                quality=100 * float(f["rate"]),
                qualified=str(f["rank_turn20"] == "1"),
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
            for state in [
                "turn",
                "others",
                "strong",
                "weak",
                "fade",
                "turn_new",
                "turn_shared",
                "added_turn",
            ]:
                group = [
                    q
                    for q in selected
                    if q["state"] == state
                    or (state == "others" and q["state"] != "turn")
                    or (
                        state == "turn_new"
                        and q["state"] == "turn"
                        and q["base_match"] == "False"
                    )
                    or (
                        state == "turn_shared"
                        and q["state"] == "turn"
                        and q["base_match"] == "True"
                    )
                    or (
                        state == "added_turn"
                        and q["state"] == "turn"
                        and q["role"] == "added"
                    )
                ]
                groups.append(dict(key=k, period=period, state=state, **stats(group)))
    for k in list(specs)[1:]:
        for ref in [base, "Rpos"] if k == "T4" else [base]:
            target = by_key[k]
            original = by_key[ref]
            for side, chosen, other, same in [
                ("matched", target, original, True),
                ("new", target, original, False),
                ("missed", original, target, False),
            ]:
                group = [v for p, v in chosen.items() if (p in other) == same]
                pairs.append(dict(key=k, reference=ref, side=side, **stats(group)))
    for k in specs:
        qs = [q for q in groups if q["key"] == k and q["period"] == "post"]
        for col in ["closed", "peak30", "peak50", "peak100"]:
            assert sum(q[col] for q in qs if q["state"] in ["turn", "others"]) == int(
                comparison[k, "post"][col]
            )
        if k == base:
            assert (
                qs[0]["closed"],
                qs[0]["peak30"],
                qs[0]["peak50"],
                qs[0]["peak100"],
            ) == (40, 7, 4, 1)
    write("selection.csv", results)
    write("signal_details.csv", signals)
    write("turn_groups.csv", groups)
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
