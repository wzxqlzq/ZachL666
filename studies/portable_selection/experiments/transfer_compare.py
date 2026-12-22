"""Keep all alternatives and quantify the scale of pool-specific gains."""

from pathlib import Path
import sys
import numpy as np
from .common import guard, dump, write
from .transfer_stats import (
    collect,
    panel,
    paired,
    cross_ranks,
    screen,
    value,
    block,
)
from .transfer_replay import POOLS, BOOKS, MAIN, MODES, FOCUS
from .transfer_split import splits

JOBS = {
    "052": "eac27e55dc1f0502f0f940f4e56874efeb7691efb0226e7871f1a3efcef78e64",
    "053": "00d6a2e1a5931376b352e0dd3cf2cc548771128fc71d49b8463a4f85c9cb8b74",
    "054": "961446dd61ec2c3bc77b1e5dd45d91ae6a79133b37edfdf69603eece85360159",
}


def summary(root, storage):
    guard(root)
    days, spec, data, acct = collect(storage, JOBS)
    allcurves = panel(data)
    stress = panel(data, "delay")
    assert len(allcurves) == 177 and set(stress) == set(BOOKS)
    grid = {k: v for k, v in allcurves.items() if spec[k]["group"] == "grid"}
    assert len(grid) == 120
    ranges = {
        "full": (0, len(days)),
        "early": block(days, 2017, 2022),
        "late": block(days, 2022),
        "recent": block(days, 2025),
    }
    extended = {**ranges, **{str(y): block(days, y, y + 1) for y in range(2017, 2027)}}
    raw = []
    for key in allcurves:
        for a in POOLS:
            for m in MODES:
                path = allcurves[key][a, m]
                r = acct["base", 0, key, a, m]
                for period, (i, j) in (extended if key in FOCUS else ranges).items():
                    x = value(path, i, j)
                    raw.append(
                        dict(
                            strategy=key,
                            source=spec[key]["strategy"],
                            variant=spec[key]["variant"],
                            group=spec[key]["group"],
                            pool=a,
                            case=m,
                            period=period,
                            begin=days[i],
                            end=days[j - 1],
                            **x,
                            buys=r["buys"] if period == "full" else "",
                            weight=r["avg_weight"] if period == "full" else "",
                        )
                    )
    write(root / "periods.csv", raw)
    lookup = {(r["strategy"], r["pool"], r["case"], r["period"]): r for r in raw}
    controls = []
    for k in FOCUS:
        for a in POOLS:
            for m in MODES:
                r = lookup[k, a, m, "full"]
                extra = {
                    period: lookup[k, a, m, period]["sharpe"]
                    for period in ["early", "late", "recent"]
                }
                if k in stress:
                    s = value(stress[k][a, m])
                    extra.update(delay_s=s["sharpe"], delay_dd=s["mdd"])
                else:
                    extra.update(delay_s="", delay_dd="")
                controls.append(dict(r, **extra))
                if k in BOOKS:
                    print(
                        "main",
                        k,
                        a,
                        m,
                        *[round(r[z], 4) for z in ["cagr", "sharpe", "mdd"]],
                        *[
                            round(extra[z], 3)
                            for z in ["early", "late", "recent", "delay_s"]
                        ],
                    )
    write(root / "baseline.csv", controls)
    intervals = []
    for b in [60, 20, 120]:
        pairs = paired(allcurves, blocksize=b)
        intervals.extend(pairs)
        if b == 60:
            for r in pairs:
                print(
                    "interaction",
                    r["control"],
                    r["case"],
                    *[
                        round(r[x], 4)
                        for x in ["CSI", "F300", "gap", "lo", "hi", "sim_lo", "sim_hi"]
                    ],
                )
    write(root / "interactions.csv", intervals)
    exploratory = [
        k
        for k, opt in spec.items()
        if opt["strategy"] == MAIN
        and opt["group"] in ("local", "rank")
        and opt["variant"] != "cap27"
    ]
    followup = paired(allcurves, controls=exploratory)
    write(root / "posthoc.csv", followup)
    for r in followup:
        if r["lo"] > 0 or r["hi"] < 0 or r["control"].endswith("_n8"):
            print(
                "explore",
                r["control"],
                r["case"],
                *[round(r[x], 4) for x in ["gap", "lo", "hi", "sim_lo", "sim_hi"]],
            )
    grids = []
    gridstats = []
    local = []
    near = []
    mech = []
    for period, (i, j) in ranges.items():
        r, reps, group = cross_ranks(grid, i, j)
        gridstats.append(dict(period=period, **group))
        print("grid", period, group)
        for k in sorted(grid):
            z = {"period": period, "strategy": k, "representative": reps[k]}
            for a in POOLS:
                z.update({a + "_" + field: f for field, f in r[a][k].items()})
            grids.append(z)
            if period == "full" and k in FOCUS:
                print(
                    "rank",
                    k,
                    *[
                        (round(r[a][k]["score"], 4), r[a][k]["eligible_rank"])
                        for a in POOLS
                    ],
                )
        x = {a: screen(allcurves, a, i, j) for a in POOLS}
        for key, opt in spec.items():
            if (
                key not in FOCUS
                and opt["group"] == "grid"
                and key
                not in {
                    "22A-25-FR",
                    "24N-25-FR",
                    "30A-25-VH",
                    "30A-26-VL",
                    "30A-26-TH",
                    "30A-26-BH",
                    "30A-26-WH",
                }
            ):
                continue
            base = MAIN if opt["group"] == "grid" else opt["strategy"]
            tag = key if opt["group"] == "grid" else opt["variant"]
            row = dict(
                period=period, strategy=key, source=base, variant=tag, kind=opt["group"]
            )
            for a in POOLS:
                v = x[a][key]
                row.update(
                    {
                        a + "_s": v["score"],
                        a + "_dd": v["dd"],
                        a + "_diff": v["score"] - x[a][base]["score"],
                        a + "_pass": v["valid"],
                    }
                )
            row["gap"] = row["CSI_diff"] - row["F300_diff"]
            row["same"] = int(
                all(
                    acct["base", 0, base, a, m]["order_sha"]
                    == acct["base", 0, key, a, m]["order_sha"]
                    for a in POOLS
                    for m in MODES
                )
            )
            local.append(row)
            if base == MAIN and period == "full":
                print(
                    "neighborhood",
                    tag,
                    *[
                        round(row[k], 4)
                        for k in [
                            "CSI_s",
                            "F300_s",
                            "CSI_diff",
                            "F300_diff",
                            "CSI_dd",
                            "F300_dd",
                        ]
                    ],
                    row["same"],
                )
        for a in POOLS:
            for base in BOOKS:
                for kind, filters in [
                    (
                        "execution",
                        {
                            "trail11",
                            "trail13",
                            "risk08",
                            "risk12",
                            "break45",
                            "break65",
                            "atr15",
                            "atr25",
                            "stop175",
                            "stop225",
                        },
                    ),
                    ("selection", {"atr8", "atr12", "corr70", "corr90", "n8", "n12"}),
                ]:
                    group = [
                        r
                        for r in local
                        if r["period"] == period
                        and r["source"] == base
                        and r["variant"] in filters
                    ]
                    assert len(group) == len(filters)
                    vs = [row[a + "_s"] for row in group]
                    d = [row[a + "_dd"] for row in group]
                    near.append(
                        dict(
                            period=period,
                            source=base,
                            pool=a,
                            kind=kind,
                            n=len(vs),
                            ref=x[a][base]["score"],
                            median=np.median(vs),
                            low=min(vs),
                            high=max(vs),
                            passnum=sum(n <= 0.30 for n in d),
                            worst=max(d),
                            better=sum(t > x[a][base]["score"] + 1e-12 for t in vs),
                        )
                    )
        for a in POOLS:
            for m in MODES:

                def s(k, a=a, m=m, period=period):
                    return lookup[k, a, m, period]["sharpe"]

                for plus, minus, what in [
                    (MAIN, "30A-26-FH", "volatility_H"),
                    ("30A-26-VR", "30A-26-FR", "volatility_R"),
                    (MAIN, "30A-26-VR", "buffer_V"),
                    ("30A-26-FH", "30A-26-FR", "buffer_F"),
                    (MAIN, MAIN + "_budget0", "budget"),
                    ("24A-25-FR", "22A-25-FR", "cap24"),
                    ("22A-25-FR", "22N-25-FR", "budget22"),
                ]:
                    mech.append(
                        dict(
                            period=period,
                            pool=a,
                            case=m,
                            plus=plus,
                            minus=minus,
                            what=what,
                            delta=s(plus) - s(minus),
                        )
                    )
    write(root / "grid.csv", grids)
    write(root / "grid_stats.csv", gridstats)
    write(root / "local.csv", local)
    write(root / "sensitivity.csv", near)
    write(root / "mechanism.csv", mech)
    rows, summary, rejected = splits(grid, days)
    write(root / "splits.csv", rows)
    write(root / "split_stats.csv", summary)
    dump(root / "unselected.json", rejected)
    for x in summary:
        print(
            "split",
            x["years"],
            x["origin"],
            x["scenario"],
            x["n"],
            x["low"],
            round(x["low_rate"], 3),
            round(x["median"], 4),
            x["failed"],
        )
    audit = dict(
        curves=len(data),
        kept=len(allcurves),
        accounts=len(acct),
        checks=sum(int(x["attempts"]) for x in acct.values()),
        max_error=max(float(x["max_error"]) for x in acct.values()),
        same27=all(
            acct["base", 0, MAIN, a, m]["order_sha"]
            == acct["base", 0, MAIN + "_cap27", a, m]["order_sha"]
            for a in POOLS
            for m in MODES
        ),
    )
    dump(root / "checks.json", audit)
    print(audit)


if __name__ == "__main__":
    summary(*map(Path, sys.argv[1:]))
