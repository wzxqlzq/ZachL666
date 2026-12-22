"""Validate date-aligned A-share ledgers, summarize filters and compute paired checks."""

import csv
import gzip
import sys
from collections import defaultdict
from pathlib import Path
from math import fsum
import numpy as np
from .common import guard, read, write, load, dump, seal
from .cn_analysis import metrics, resample, MODES
from .screen import ARMS
from .screen_cap import SCOPES, MARKET
from .screen_data import PICK_PIN, SIZE_PIN

VERIFY = {
    "017": PICK_PIN,
    "022": "3f5ba8330dba39518056bd5bd9f6867e11c72914ee7869b04ba8b6710b24690e",
    "023": MARKET,
    "024": SIZE_PIN,
    "025": "607d4ae327593c4b87ecb544cf0987fa547188d8088a2b808b389ecb42dba799",
    "027": "33d272c0e6567bc1ef923bd21f2603adba93655a871cfb495e12add82d9e33b7",
}
SOURCE = {
    "2017": ("017", "022", ARMS, "2017-01-03"),
    "2018": ("024", "027", SCOPES, "2018-01-08"),
}


def inspect(root, storage, year):
    rank, ledger, specs, start = SOURCE[year]
    src = storage / ledger
    weeks = read(storage / rank / "choices.csv")
    days = load(src / "meta.json")["days"]
    loc = days.index(start)
    dates = days[loc:]
    assert len(dates) > 2000 and dates[-1] == "2026-09-24"
    rows = read(src / "accounts.csv")
    assert not load(src / "claims.json") and len(rows) == 4 * len(specs)
    with np.load(src / "nav.npz") as z:
        nav = dict(z)
    trades = defaultdict(list)
    for t in read(src / "trades.csv"):
        trades[t["tag"]].append(t)
    assert len(nav) == len(trades) == len(rows)
    detail, summary, costs = [], [], []
    for x in rows:
        arm, m, kind = x["arm"], x["case"], x["scenario"]
        tag = "__".join([kind, arm, m])
        d = nav[tag]
        assert np.all(d[: loc + 1] == 1e7)
        a = d[loc:]
        assert len(a) == len(dates) + 1
        with gzip.open(src / (tag + "_daily.csv.gz"), "rt", encoding="utf-8-sig") as f:
            cashlog = list(csv.DictReader(f))
        assert len(cashlog) == len(days)
        for i, r in enumerate(cashlog):
            assert r["day"] == days[i] and float(r["nav"]) == d[i + 1]
            assert (
                abs(fsum(float(r[k]) for k in ("cash", "mv", "receivable")) - d[i + 1])
                < 1e-5
            )
        held = trades[tag]
        assert len(held) == int(x["buys"])
        assert abs(fsum(float(t["net"]) for t in held) - (a[-1] - 1e7)) < 1e-5
        if specs[arm][0] in ("CSI", "bridge", "outside"):
            assert all(
                int(t["member"]) == int(specs[arm][0] != "outside") for t in held
            )
        pick = [r for r in weeks if r["universe"] == arm and r["week"] >= start]
        slots = [int(r["slots"]) for r in pick]
        assert len(pick) == (446 if loc else 498) and all(0 <= z <= 10 for z in slots)
        net = metrics(a)
        stat = dict(
            sample=year,
            arm=arm,
            case=m,
            scenario=kind,
            **net,
            start=start,
            days=len(dates),
            weeks=len(slots),
            full=slots.count(10),
            empty=slots.count(0),
            slots=np.mean(slots),
            eligible=np.mean([int(v["size"]) for v in pick]),
            same=np.mean([int(v["overlap"]) for v in pick]),
            indexpick=sum(int(v["inside"]) for v in pick) / sum(slots),
            buys=len(held),
            indexbuy=sum(int(t["member"]) for t in held) / len(held),
            exposure=np.mean([float(v["mv"]) / float(v["nav"]) for v in cashlog[loc:]]),
            fees=fsum(
                float(x[k]) for k in ("stamp", "commission", "transfer", "slippage")
            )
            / 1e4,
            large=int(x["same_day_large"]),
            proxy=int(x["proxy"]),
            gaps=int(x["gaps"]),
            watch=int(x["watch"]),
            peakday=dates[net["peak"] - 1] if net["peak"] else "期初",
            lowday=dates[net["valley"] - 1],
            ending=a[-1] / 1e4,
        )
        for member in (1, 0):
            names = [t for t in held if int(t["member"]) == member]
            stat["inside" if member else "outside"] = (
                fsum(float(t["net"]) for t in names) / 1e4
            )
        summary.append(stat)
        if kind == "base":
            print(
                year,
                arm,
                m,
                *[
                    round(stat[k], 4)
                    for k in (
                        "cagr",
                        "sharpe",
                        "mdd",
                        "exposure",
                        "indexpick",
                        "indexbuy",
                    )
                ],
                stat["gaps"],
            )
            for phase in ["2022+", "2025+"] + sorted({v[:4] for v in dates}):
                ids = (
                    [i for i, v in enumerate(dates) if v >= phase[:4]]
                    if phase.endswith("+")
                    else [i for i, v in enumerate(dates) if v[:4] == phase]
                )
                detail.append(
                    dict(
                        sample=year,
                        arm=arm,
                        case=m,
                        period=phase,
                        begin=dates[ids[0]],
                        end=dates[ids[-1]],
                        **metrics(a[ids[0] : ids[-1] + 2]),
                    )
                )
        assert all(v["entry"] >= start for v in held)
    for x in summary:
        same = [
            t
            for t in summary
            if t["arm"] == x["arm"] and t["scenario"] == x["scenario"]
        ]
        assert len(same) == 2
        x["passpair"] = int(max(t["mdd"] for t in same) <= 0.30)
    write(
        root / ("nav" + year + ".csv"),
        [
            dict(
                day=day,
                **{
                    tag[6:]: curve[loc + 1 + i] / 1e7
                    for tag, curve in nav.items()
                    if tag.startswith("base__")
                },
            )
            for i, day in enumerate(dates)
        ],
    )
    comparators = [(k, "CSI") for k in specs if k != "CSI"]
    if loc:
        comparators += [
            ("size", "known"),
            ("sizecash", "knowncash"),
            ("sizesetup", "knownsetup"),
            ("sizegates", "knowngates"),
            ("sizecash", "size"),
            ("sizesetup", "sizecash"),
            ("sizegates", "sizesetup"),
            ("exsizecash", "sizecash"),
            ("admitcash", "sizecash"),
            ("admitgates", "sizegates"),
        ]
    else:
        comparators += [
            (k, "all")
            for k in ("cash", "ma", "floor", "wait", "band", "setup", "allgates")
        ] + [("allgates", "setup"), ("cashfloor", "cash"), ("setup", "cashfloor")]
    for m in MODES:
        groups = list(specs)
        curves = np.stack([nav["base__" + k + "__" + m][loc:] for k in groups], 1)
        s, a = resample(curves, 60)
        for g, b in comparators:
            j, k = groups.index(g), groups.index(b)
            delta = dict(sample=year, case=m, arm=g, control=b)
            for field, v in [("sharpe", s), ("cagr", a)]:
                lo, hi = np.quantile(v[:, j] - v[:, k], [0.025, 0.975])
                delta[field] = (
                    metrics(curves[:, j])[field] - metrics(curves[:, k])[field]
                )
                delta[field + "_lo"] = lo
                delta[field + "_hi"] = hi
            costs.append(delta)
    return summary, detail, costs


def main(root, storage):
    guard(root)
    for k, h in VERIFY.items():
        assert seal(storage / k) == h
    dump(root / "verified.json", VERIFY)
    blocks = [inspect(root, storage, k) for k in SOURCE]
    for j, key in enumerate(["performance", "phases", "intervals"]):
        write(root / (key + ".csv"), blocks[0][j] + blocks[1][j])


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
