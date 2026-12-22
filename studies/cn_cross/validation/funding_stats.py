"""Matched funding, unit size, concentration, and path-based sensitivity tests."""

from collections import defaultdict
import csv
import json
from math import fsum
from pathlib import Path
import sys
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.strategies.funding import RATES, CAPS
from studies.cn_cross.validation.refill import check
from studies.cn_cross.validation.pyramid_stats import resample, PERIODS
from studies.cn_cross.validation.metrics import (
    performance,
    rolling,
    sharpe,
    BLOCKS,
    DRAWS,
    SEED,
)


def stress(rr, cash, nav, interest=0.05):
    # Charge only debt outstanding at the preceding close.
    assert len(rr) == len(cash) == len(nav)
    debt = np.maximum(-cash, 0) / nav
    return rr - np.r_[0.0, debt[:-1]] * (interest / 252)


def scaled(rr, multiplier=1.0):
    assert 0 < multiplier <= 1 and min(rr) > -1
    r = rr * multiplier
    return performance(np.r_[1.0, (1 + r).cumprod()], r)


def contrasts():
    for r in RATES:
        for q, w in [("UP", "US"), ("FP", "FS"), ("UP", "FP"), ("US", "FS")]:
            yield q + r, w + r
    for p in ["FP", "FS", "UP", "US"]:
        r = list(RATES)
        for u, v in zip(r[1:], r[:-1], strict=True):
            yield p + u, p + v
        yield p + "050", p + "100"
        yield p + "025", p + "050"
        yield p + "025", p + "100"
        yield p[0] + "P025", p[0] + "S100"
        yield p[0] + "P0125", p[0] + "S050"
    for m in [*CAPS, "taper"]:
        yield m, "FP100"
    for m in ["late", "freepool"]:
        yield m, "FP050"


def legs_pnl(root):
    sums = defaultdict(float)
    with (root / "audit/legs.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            for p, v in (("all", "profit"), ("post", "post")):
                sums[row["mode"], row["case"], p, int(row["layer"])] += float(row[v])
    return sums


def stats(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    inputs = json.loads((root / "inputs.json").read_bytes())
    days = inputs["days"][120:]
    assert len(days) == 2417 and days[1216] == "2021-12-31"
    meta = json.loads((root / "design.json").read_bytes())
    checks = read(root / "audit/checks.csv")
    assert len(checks) + len(json.loads((root / "disabled.json").read_bytes())) == 180
    out = root / "tables"
    out.mkdir()
    pnl = legs_pnl(root)
    tables = defaultdict(list)
    metrics = {}
    matrices = {}
    for c in checks:
        k, m = c["case"], c["mode"]
        path = root / "accounts" / m / k
        summary = json.loads((path / "summary.json").read_bytes())
        orders = read(path / "orders.csv")
        adds = read(path / "adds.csv") if (path / "adds.csv").exists() else []
        fees = fsum(float(o["commission"]) for o in orders) + fsum(
            float(a["fee"]) for a in adds
        )
        check(fees, summary.get("all_commission", summary["commission"]))
        with np.load(root / "audit" / f"{m}_{k}.npz") as a:
            d = {v: a[v] for v in a.files}
        nav = np.r_[INITIAL, d["nav"]]
        rr = np.diff(nav) / nav[:-1]
        check(sharpe(rr), summary["sharpe"])
        check(nav[-1], summary["final_equity"])
        check(max(d["top1"]), c["max_stock"])
        r5 = stress(rr, d["cash"], nav[1:])
        assert min(r5) > -1 and (m.startswith("U") or np.array_equal(r5, rr))
        matrices[m, k] = rr
        base = dict(case=k, mode=m)
        for year in range(2017, 2027):
            ys = [j for j, day in enumerate(days) if day.startswith(str(year))]
            tables["years"].append(
                dict(**base, year=year, ret=nav[ys[-1] + 1] / nav[ys[0]] - 1)
            )
        for p, i in PERIODS:
            period = dict(**base, period=p)
            perf = performance(nav[i:], rr[i:])
            s = scaled(r5[i:])
            windows = rolling(days[i:], rr[i:])
            for day, value in windows:
                tables["windows"].append(dict(**period, day=day, sharpe=value))
            b = {t: x[i:] for t, x in d.items()}
            has = b["names"] > 0
            assert has.any()
            hits = sum(x > 1 for day, x in windows)
            buys = [
                o
                for o in orders
                if o["side"] == "BUY"
                and o["status"] in ("FILLED", "REJECTED")
                and o["time"][:10] >= days[i]
            ]
            reject = sum(o["reason"] == "insufficient_cash" for o in buys)
            partial = sum(0 < int(o["filled"]) < int(o["requested"]) for o in buys)
            new = sum(int(o["filled"]) > 0 for o in buys)
            a = [t for t in adds if t["day"] >= days[i]]
            fills = [t for t in a if int(t["qty"]) > 0]
            legs = [pnl[m, k, p, j] for j in range(1, 5)]
            check(sum(legs), perf["end"] - perf["opening"])
            x = dict(
                **period,
                **perf,
                unit=meta["policies"][m][0],
                hits=hits,
                windows=len(windows),
                rate=hits / len(windows),
                names=b["names"].mean(),
                invested=has.mean(),
                usage=b["gross"].mean(),
                leverage=b["gross"].max(),
                peak_day=days[i + int(b["gross"].argmax())],
                largest=b["top1"].max(),
                avg_top1=b["top1"].mean(),
                high=(b["top1"] > 0.5).mean(),
                borrow=int(sum(b["cash"] < 0)),
                end_debt=max(0.0, -b["cash"][-1]),
                max_debt=max(0.0, -b["cash"].min()),
                avg_debt=(np.maximum(-b["cash"], 0) / b["nav"]).mean(),
                **{
                    key: b[key][has].mean()
                    for key in ["effective", "weight", "weight3", "hhi"]
                },
                q10=np.quantile(b["effective"][has], 0.1),
                eff_median=np.median(b["effective"][has]),
                buys=new,
                tries=len(buys),
                partial=partial,
                reject=reject,
                reject_rate=reject / len(buys),
                attempts=len(a),
                fills=len(fills),
                cash=sum(t["reason"] == "cash" for t in a),
                add_small=sum(int(t["qty"]) < int(t["unit"]) for t in fills),
                n4=sum(t["layer"] == "4" for t in fills),
                added=sum(legs[1:]),
                **{f"leg{j + 1}": v for j, v in enumerate(legs)},
                annual5=s["annual"],
                sharpe5=s["sharpe"],
                drawdown5=s["drawdown"],
            )
            if not i:
                assert (
                    new == int(c["trades"])
                    and len(fills) == int(c["fills"])
                    and int(c["cash"]) == x["cash"]
                )
            tables["metrics"].append(x)
            metrics[m, k, p] = x
        full, post = [metrics[m, k, p] for p, i in PERIODS]
        passes = int(
            min(full["sharpe"], post["sharpe"]) > 1
            and min(full["rate"], post["rate"]) >= 0.8
            and full["drawdown"] >= -0.25
        )
        for x in (full, post):
            x["threshold"] = passes
            x["candidate"] = int(passes and not m.startswith("U"))
    pairs = list(dict.fromkeys(contrasts()))
    with (out / "sampling.json").open("x") as f:
        json.dump(
            dict(
                seed=SEED,
                draws=DRAWS,
                blocks=BLOCKS,
                paired=pairs,
                script=digest(Path(__file__)),
            ),
            f,
        )
    print(
        "paths",
        len(checks),
        "passed",
        sum(x["candidate"] for x in tables["metrics"] if x["period"] == "all"),
        flush=True,
    )
    for k in meta["pools"]:
        modes = [m for m in meta["policies"] if (m, k) in matrices]
        for p, i in PERIODS:
            mat = np.stack([matrices[m, k][i:] for m in modes], axis=1)
            with exclusive():
                boot = {b: resample(mat, b) for b in BLOCKS}
            for m, n in pairs:
                if m not in modes or n not in modes:
                    continue
                x, y = [metrics[z, k, p] for z in (m, n)]
                target = min(x["vol"], y["vol"])
                a, b = [
                    scaled(matrices[z, k][i:], target / row["vol"])
                    for z, row in [(m, x), (n, y)]
                ]
                check(a["vol"], b["vol"])
                fields = "annual sharpe drawdown vol rate names effective weight weight3 usage largest reject_rate fills annual5 sharpe5 drawdown5".split()
                row = dict(
                    case=k,
                    period=p,
                    trial=m,
                    base=n,
                    **{f: x[f] - y[f] for f in fields},
                    target=target,
                    trial_vol=a["annual"],
                    base_vol=b["annual"],
                    equal=a["annual"] - b["annual"],
                    eqdd=a["drawdown"] - b["drawdown"],
                )
                for length in BLOCKS:
                    v = boot[length]
                    diff = v[modes.index(m)] - v[modes.index(n)]
                    low, high = np.quantile(diff, [0.025, 0.975])
                    row["low" + str(length)] = low
                    row["high" + str(length)] = high
                tables["effects"].append(row)
        print(k, len(tables["effects"]), flush=True)
    for name, rows in tables.items():
        write(out / (name + ".csv"), rows)
        print(name, len(rows))


if __name__ == "__main__":
    stats(Path(sys.argv[1]))
