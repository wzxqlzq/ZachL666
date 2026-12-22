"""Control-matched statistics for per-layer budgets and ATR% diagnostics."""

from pathlib import Path
from collections import defaultdict
from itertools import groupby
from io import BytesIO, StringIO
import csv
import json
import sys
import numpy as np

from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.dual import frozen
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.validation.refill import check
from studies.cn_cross.validation.pyramid_stats import PERIODS, resample
from studies.cn_cross.validation.metrics import (
    performance,
    rolling,
    BLOCKS,
    SEED,
    DRAWS,
)
from studies.cn_cross.validation.funding_stats import scaled

PAIRS = [
    ("D", "R"),
    ("D", "FP050"),
    ("D", "limit050"),
    ("D", "FS100"),
    ("D", "DS"),
    ("D", "FS050"),
    ("D20", "D"),
    ("R", "FP050"),
    ("H25", "D"),
    ("H75", "D"),
    ("H10", "D"),
    ("H75", "limit050"),
    ("H10", "limit050"),
    ("Q25", "H25"),
    ("Q50", "D"),
    ("Q75", "H75"),
    ("Q10", "H10"),
    ("G", "D"),
    ("J", "D"),
    ("L", "D"),
    ("equal", "single"),
    ("decay", "single"),
    ("decay", "equal"),
    ("equal", "Q50"),
    ("single", "FS100"),
    ("D", "single"),
    ("D20", "limit050"),
    ("Q50", "limit050"),
]


def group_legs(root, tables, days):
    intervals = [
        (0, 0.015, "<1.5%"),
        (0.015, 0.025, "1.5–2.5%"),
        (0.025, 0.05, "2.5–5%"),
        (0.05, np.inf, "≥5%"),
    ]
    with (root / "audit/legs.csv").open(encoding="utf-8-sig", newline="") as f:
        for (m, k), rows in groupby(
            csv.DictReader(f), key=lambda v: (v["mode"], v["case"])
        ):
            records = list(rows)
            for p, i in PERIODS:
                selected = [r for r in records if r["day"] >= days[i]]
                for label, subset in [("全部", selected)] + [
                    (str(j), [r for r in selected if int(r["layer"]) == j])
                    for j in range(1, 5)
                ]:
                    if not subset:
                        continue

                    def mean(field, items):
                        return sum(float(x[field]) for x in items) / len(items)

                    fund = sum(x["binding"] == "fund" for x in subset)
                    tables["layers"].append(
                        dict(
                            mode=m,
                            case=k,
                            period=p,
                            layer=label,
                            n=len(subset),
                            fund=fund,
                            fundshare=fund / len(subset),
                            risk=len(subset) - fund,
                            atrp=mean("atrp", subset),
                            ruse=mean("ruse", subset),
                            fuse=mean("fuse", subset),
                            peak_risk=max(float(r["ruse"]) for r in subset),
                            peak_fund=max(float(r["fuse"]) for r in subset),
                        )
                    )
                for lo, hi, label in intervals:
                    chunk = [x for x in selected if lo <= float(x["atrp"]) < hi]
                    if chunk:
                        tables["atr"].append(
                            dict(
                                mode=m,
                                case=k,
                                period=p,
                                band=label,
                                n=len(chunk),
                                share=len(chunk) / len(selected),
                                fundshare=sum(r["binding"] == "fund" for r in chunk)
                                / len(chunk),
                                ruse=mean("ruse", chunk),
                                fuse=mean("fuse", chunk),
                            )
                        )


def summarize_path(data, m, k, days, counts, tables, metrics, matrices):
    nav = np.r_[INITIAL, data["nav"]]
    rr = np.diff(nav) / nav[:-1]
    matrices[m, k] = (rr, data["gross"], data["effective"])
    for p, i in PERIODS:
        stats = performance(nav[i:], rr[i:])
        windows = rolling(days[i:], rr[i:])
        for day, value in windows:
            tables["windows"].append(
                dict(mode=m, case=k, period=p, day=day, sharpe=value)
            )
        b = {key: arr[i:] for key, arr in data.items()}
        held = b["names"] > 0
        hits = sum(s > 1 for day, s in windows)
        row = dict(
            mode=m,
            case=k,
            period=p,
            **stats,
            hits=hits,
            windows=len(windows),
            rate=hits / len(windows),
            names=b["names"].mean(),
            usage=b["gross"].mean(),
            largest=b["top1"].max(),
            high=(b["top1"] > 0.5).mean(),
            effective=b["effective"][held].mean(),
            weight=b["weight"][held].mean(),
            weight3=b["weight3"][held].mean(),
            **counts[p],
        )
        metrics[m, k, p] = row
        tables["metrics"].append(row)
    a, b = [metrics[m, k, p] for p, i in PERIODS]
    passed = int(
        min(a["sharpe"], b["sharpe"]) > 1
        and min(a["rate"], b["rate"]) >= 0.8
        and a["drawdown"] >= -0.25
    )
    for row in [a, b]:
        row["passed"] = passed
    for year in range(2017, 2027):
        ys = [j for j, d in enumerate(days) if d.startswith(str(year))]
        tables["years"].append(
            dict(mode=m, case=k, year=year, ret=nav[ys[-1] + 1] / nav[ys[0]] - 1)
        )


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    dest = root / "tables"
    dest.mkdir()
    days = json.loads((root / "inputs.json").read_bytes())["days"][120:]
    assert len(days) == 2417 and days[1216] == "2021-12-31"
    spec = json.loads((root / "design.json").read_bytes())
    tables = defaultdict(list)
    metrics = {}
    matrices = {}
    checks = read(root / "audit/checks.csv")
    assert len(checks) == 114
    for c in checks:
        m, k = c["mode"], c["case"]
        folder = (
            root / "accounts" / m / k
            if m in spec["policies"]
            else root / "tmp" / (m + k)
        )
        orders = read(folder / "orders.csv")
        adds = read(folder / "adds.csv") if (folder / "adds.csv").exists() else []
        counts = {}
        for p, i in PERIODS:
            buys = [
                r
                for r in orders
                if r["side"] == "BUY"
                and r["status"] in ("REJECTED", "FILLED")
                and r["time"][:10] >= days[i]
            ]
            a = [r for r in adds if r["day"] >= days[i]]
            fills = [r for r in a if int(r["qty"]) > 0]
            rejected = sum(x["reason"] == "insufficient_cash" for x in buys)
            counts[p] = dict(
                buys=sum(x["status"] == "FILLED" for x in buys),
                tries=len(buys),
                reject=rejected,
                reject_rate=rejected / len(buys),
                attempts=len(a),
                fills=len(fills),
                cash=sum(r["reason"] == "cash" for r in a),
                n4=sum(int(r["layer"]) == 4 for r in fills),
            )
            if not i:
                assert len(fills) == int(c["fills"]) and counts[p]["buys"] == int(
                    c["trades"]
                )
        with np.load(root / "audit" / f"{m}_{k}.npz") as f:
            summarize_path(
                {key: f[key] for key in f.files},
                m,
                k,
                days,
                counts,
                tables,
                metrics,
                matrices,
            )
        stats = json.loads((folder / "summary.json").read_bytes())
        for field, source in [("sharpe", "sharpe"), ("end", "final_equity")]:
            check(metrics[m, k, "all"][field], stats[source])
    with frozen("016") as z:
        old = {
            (x["mode"], x["case"], x["period"]): x
            for x in csv.DictReader(
                StringIO(z.read("tables/metrics.csv").decode("utf-8-sig"))
            )
        }
        for m in ["FS100", "FS050"]:
            for k in spec["pools"]:
                counts = {}
                for p, _ in PERIODS:
                    r = old[m, k, p]
                    counts[p] = {
                        key: float(r[key])
                        for key in "buys tries reject reject_rate attempts fills cash n4".split()
                    }
                with np.load(BytesIO(z.read(f"audit/{m}_{k}.npz"))) as f:
                    summarize_path(
                        {key: f[key] for key in f.files},
                        m,
                        k,
                        days,
                        counts,
                        tables,
                        metrics,
                        matrices,
                    )
        for m in ["FS100", "FS050", "FP050"]:
            for k in spec["pools"]:
                for p, _ in PERIODS:
                    for key in "annual sharpe drawdown vol effective usage names rate reject_rate".split():
                        check(old[m, k, p][key], metrics[m, k, p][key])
    with frozen("017") as z:
        for x in csv.DictReader(StringIO(z.read("capped.csv").decode("utf-8-sig"))):
            if x["mode"] == "limit050":
                for key in "annual sharpe drawdown effective rate".split():
                    check(x[key], metrics["limit050", x["case"], x["period"]][key])
    assert len(metrics) == 252
    print(
        "passed",
        [(m, k) for (m, k, p), x in metrics.items() if x["passed"] and p == "all"],
    )
    group_legs(root, tables, days)
    with (dest / "sampling.json").open("x") as f:
        json.dump(
            dict(
                pairs=PAIRS,
                seed=SEED,
                draws=DRAWS,
                blocks=BLOCKS,
                sha=digest(Path(__file__)),
            ),
            f,
        )
    for k in spec["pools"]:
        modes = list(dict.fromkeys(t for pair in PAIRS for t in pair))
        for p, i in PERIODS:
            r = np.column_stack([matrices[m, k][0][i:] for m in modes])
            with exclusive():
                samples = {b: resample(r, b) for b in BLOCKS}
            for m, n in PAIRS:
                a, b = [metrics[v, k, p] for v in (m, n)]
                target = min(a["vol"], b["vol"])
                x, y = modes.index(m), modes.index(n)
                u, v = (
                    scaled(r[:, x], target / a["vol"]),
                    scaled(r[:, y], target / b["vol"]),
                )
                check(u["vol"], v["vol"])
                row = dict(
                    case=k,
                    period=p,
                    trial=m,
                    base=n,
                    **{
                        f: a[f] - b[f]
                        for f in "annual sharpe drawdown usage effective weight weight3 reject_rate".split()
                    },
                    target=target,
                    equal=u["annual"] - v["annual"],
                    equaldd=u["drawdown"] - v["drawdown"],
                )
                for length, vals in samples.items():
                    row["low" + str(length)], row["high" + str(length)] = np.quantile(
                        vals[x] - vals[y], [0.025, 0.975]
                    )
                tables["effects"].append(row)
                left, right = matrices[m, k], matrices[n, k]
                for level in (0.0, 0.8):
                    common = (left[1][i:] > level) & (right[1][i:] > level)
                    if common.any():
                        ea, eb = [s[2][i:][common] for s in (left, right)]
                        tables["shared"].append(
                            dict(
                                case=k,
                                period=p,
                                trial=m,
                                base=n,
                                level=level,
                                days=sum(common),
                                coverage=common.mean(),
                                trial_n=ea.mean(),
                                base_n=eb.mean(),
                                improved=(ea > eb + 1e-8).mean(),
                            )
                        )
        print(k, len(tables["effects"]))
    for t, items in tables.items():
        write(dest / (t + ".csv"), items)
        print(t, len(items))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
