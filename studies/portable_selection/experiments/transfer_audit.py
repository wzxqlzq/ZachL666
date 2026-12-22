"""Independent cross-check for three original strategies, local shifts and delays."""

import sys
import gzip
import csv
from pathlib import Path
from math import fsum, sqrt, log, exp
from .transfer_replay import POOLS, BOOKS, MAIN
from .transfer_stats import collect, panel, screen, value, paired
from .common import write, guard, dump

PINS = {
    "053": "00d6a2e1a5931376b352e0dd3cf2cc548771128fc71d49b8463a4f85c9cb8b74",
    "054": "961446dd61ec2c3bc77b1e5dd45d91ae6a79133b37edfdf69603eece85360159",
}


def simple(x):
    v = list(map(float, x))
    r = [b / a - 1 for a, b in zip(v[:-1], v[1:], strict=True)]
    n = len(r)
    mu = fsum(r) / n
    vol = sqrt(fsum((z - mu) ** 2 for z in r) / (n - 1) * 252)
    peak = v[0]
    dd = 0
    for level in v:
        peak = max(level, peak)
        dd = max(dd, 1 - level / peak)
    return dict(
        sharpe=252 * mu / vol, cagr=exp(log(v[-1] / v[0]) * 252 / n) - 1, mdd=dd
    )


def verify(root, storage):
    guard(root)
    days, spec, data, acct = collect(storage, PINS)
    base = panel(data)
    delay = panel(data, "delay")
    out = []
    for (s, y, k, a, m), x in data.items():
        calc = simple(x)
        old = value(x)
        for key in calc:
            assert abs(calc[key] - old[key]) < 1e-10
        if s == "delay":
            continue
        t = acct[s, y, k, a, m]
        rec = dict(
            strategy=k,
            pool=a,
            case=m,
            **calc,
            buys=t["buys"],
            avg=t["avg_weight"],
            delay_effect="",
            largest_invest="",
            identical_main=int(t["order_sha"] == acct[s, y, MAIN, a, m]["order_sha"]),
        )
        if k in BOOKS:
            with gzip.open(
                storage / next(iter(PINS)) / (t["tag"] + "_orders.csv.gz"),
                "rt",
                encoding="utf-8-sig",
            ) as f:
                orders = list(csv.DictReader(f))
            assert len(orders) == int(t["attempts"])
            filled = [q for q in orders if q["side"] == "BUY" and int(q["qty"])]
            assert len(filled) == int(t["buys"])
            risk = spec[k]["risk"]
            usage = []
            for r in filled:
                day = days.index(r["day"])
                assert (
                    r["signal"] < r["day"]
                    and 0 < int(r["qty"]) <= int(r["submitted"])
                    and float(r["price"]) < float(r["upper"])
                )
                planned = int(r["submitted"]) * float(r["limit"]) / x[day]
                assert planned <= spec[k]["policy"]["caps"][0] + 1e-12
                assert float(r["risk"]) <= (risk * x[day] + 1e-5)
                usage.append(planned)
            rec["largest_invest"] = max(usage)
            rec["delay_effect"] = simple(delay[k][a, m])["sharpe"] - calc["sharpe"]
            print(
                "main",
                k,
                a,
                m,
                *[
                    round(rec[z], 5)
                    for z in ["cagr", "sharpe", "mdd", "delay_effect", "largest_invest"]
                ],
            )
        out.append(rec)
    write(root / "audit.csv", out)
    joint = paired(base, controls=BOOKS[1:])
    for r in joint:
        print(
            "diff",
            r["control"],
            r["case"],
            *[round(r[k], 4) for k in ["CSI", "F300", "gap", "lo", "hi"]],
        )
    write(root / "contrast.csv", joint)
    local = []
    for a in POOLS:
        score = screen(base, a)
        for k, v in score.items():
            ref = spec[k]["strategy"]
            local.append(
                dict(
                    pool=a, key=k, ref=ref, delta=v["score"] - score[ref]["score"], **v
                )
            )
            if ref == MAIN:
                print(
                    "sensitivity",
                    a,
                    k,
                    *[
                        round(q, 4)
                        for q in [v["score"], v["dd"], v["score"] - score[ref]["score"]]
                    ],
                )
    write(root / "local.csv", local)
    dump(
        root / "checks.json",
        dict(
            metrics=len(data),
            curves=len(out),
            nominal_equal=sum(
                x["identical_main"] for x in out if x["strategy"] == MAIN + "_cap27"
            ),
        ),
    )
    print("validated", len(data))


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
