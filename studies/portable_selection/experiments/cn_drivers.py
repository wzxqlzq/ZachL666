"""Rebuild full-pool daily P&L by status on actual entry and test calendar dependence."""

from ast import literal_eval
from collections import defaultdict
import csv
import gzip
import sys
from decimal import Decimal, ROUND_HALF_UP
from math import fsum
from pathlib import Path
import numpy as np
from .common import load, read, write, guard, seal, ROOT
from .cn_analysis import PINS, MODES, metrics, GROUPS

PIN13 = "739db2eff27b33ea33909469269ed9bdad6840d8547bc5fa5f8a76152baad662"


def records(src):
    with gzip.open(src, "rt", encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)


def omitted(days, nav):
    rows = []
    for m in MODES:
        for g in GROUPS:
            series = nav["base__" + g + "__" + m]
            r = series[1:] / series[:-1]
            for year in sorted({d[:4] for d in days}):
                idx = [not d.startswith(year) for d in days]
                a = metrics(np.r_[1.0, np.cumprod(r[idx])])
                rows.append(
                    dict(
                        arm=g,
                        case=m,
                        year=year,
                        **{k: a[k] for k in ("sharpe", "mdd", "cagr")},
                    )
                )
    for r in rows:
        base = next(
            q
            for q in rows
            if q["arm"] == "CSI" and q["case"] == r["case"] and q["year"] == r["year"]
        )
        r["delta"] = r["sharpe"] - base["sharpe"]
    return rows


def attribution(storage, src, mode, px, events, days, summary):
    tag = "base__all__" + mode
    grouped = defaultdict(list)
    for r in records(src / (tag + "_orders.csv.gz")):
        if int(r["qty"]):
            grouped[r["day"]].append(r)
    trades = {
        (t["entry"], t["symbol"]): t
        for t in read(src / "trades.csv")
        if t["tag"] == tag
    }
    book, origin, last, bytrade = {}, {}, {}, defaultdict(float)
    prior = 1e7
    daily = []
    for i, row in enumerate(records(src / (tag + "_daily.csv.gz"))):
        d = row["day"]
        assert days[i] == d
        gross, fees, weight = [np.zeros(2) for _ in range(3)]

        def add(s, amt, cost=0, gross=gross, fees=fees):
            key = origin[s]
            u = int(trades[key]["member"])
            gross[u] += amt
            fees[u] += cost
            bytrade[key] += amt - cost

        for s, n in book.items():
            add(s, -last[s] * n)
            if (d, s) in events:
                r = events[d, s]
                assert not float(r["rights"])
                add(
                    s,
                    float(
                        (n * Decimal(r["cash"])).quantize(
                            Decimal(".01"), rounding=ROUND_HALF_UP
                        )
                    ),
                )
                last[s] = round(last[s] * float(r["multiplier"]), 10)
        for x in grouped[d]:
            s = x["symbol"]
            buy = x["side"] == "BUY"
            if buy:
                assert s not in book
                origin[s] = d, s
            fee = fsum(
                float(x[k]) for k in ["commission", "transfer", "stamp", "slippage"]
            )
            add(s, (-1 if buy else 1) * float(x["amount"]), fee)
        book = literal_eval(row["holdings"])
        for s, n in book.items():
            b = px[s][120 + i]
            if b[4] > 0:
                last[s] = float(b[3])
            val = n * last[s]
            add(s, val)
            weight[int(trades[origin[s]]["member"])] += val
        end = float(row["nav"])
        net = gross - fees
        assert (
            abs(net.sum() - (end - prior)) < 1e-5
            and abs(weight.sum() - float(row["mv"])) < 1e-5
        )
        daily.append(
            dict(
                day=d,
                before=prior,
                after=end,
                gross=gross,
                fees=fees,
                mv=weight / end,
                net=net,
            )
        )
        prior = end
    assert bytrade.keys() == trades.keys()
    for key, v in bytrade.items():
        assert abs(v - float(trades[key]["net"])) < 1e-5
    x = next(
        t
        for t in summary
        if t["arm"] == "all" and t["case"] == mode and t["scenario"] == "base"
    )
    windows = {
        "full": daily,
        "dd": [q for q in daily if x["start"] < q["day"] <= x["trough"]],
        "late": [q for q in daily if q["day"] >= "2022"],
        "recent": [q for q in daily if q["day"] >= "2025"],
    }
    for year in sorted({day[:4] for day in days}):
        windows[year] = [q for q in daily if q["day"].startswith(year)]
    rows = []
    for label, seq in windows.items():
        begin = seq[0]["before"]
        result = seq[-1]["after"] / begin - 1
        if label == "dd":
            assert abs(result + float(x["mdd"])) < 1e-10
        for u in (1, 0):
            row = dict(
                case=mode,
                period=label,
                member=u,
                first=seq[0]["day"],
                last=seq[-1]["day"],
                total=result,
            )
            for k in ("net", "fees", "gross", "mv"):
                amount = fsum(q[k][u] for q in seq)
                row[k] = amount / len(seq) if k == "mv" else amount / begin
            rows.append(row)
        assert abs(sum(r["net"] for r in rows[-2:]) - result) < 1e-10
        if label in ["dd", "2018", "recent", "late"]:
            print(
                mode,
                label,
                *[
                    (r["member"], round(r["net"], 4), round(r["mv"], 4))
                    for r in rows[-2:]
                ],
            )
    return rows


def run(root, storage, ref):
    guard(root)
    assert ref.resolve() == (ROOT / "reference").resolve()
    for i in ["008", "011", "012"]:
        assert seal(storage / i) == PINS[i]
    assert seal(storage / "013") == PIN13
    meta = load(storage / "008/catalog.json")
    extra = np.load(storage / "008/quotes.npy", mmap_mode="r")
    old = np.load(ref / "cn_ledger_v1/bars.npy", mmap_mode="r")
    px = {s: np.asarray(extra[i]) for i, s in enumerate(meta["extra"])}
    px.update(
        {
            s: np.asarray(old[i])
            for i, s in enumerate(load(ref / "cn_ledger_v1/inputs.json")["symbols"])
        }
    )
    events = {(r["ex"], r["symbol"]): r for r in read(storage / "011/cn_actions.csv")}
    src = storage / "012"
    days = meta["days"][120:]
    summary = read(storage / "013/summary.csv")
    parts = []
    for mode in MODES:
        parts.extend(attribution(storage, src, mode, px, events, days, summary))
    write(root / "daily_attribution.csv", parts)
    with np.load(src / "nav.npz") as z:
        gaps = omitted(days, z)
    write(root / "drop_year.csv", gaps)
    print("max delta", max(r["delta"] for r in gaps if r["arm"] != "CSI"))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
