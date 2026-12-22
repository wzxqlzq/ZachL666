"""Matched initial risk, stop and execution comparisons across all portfolios."""

from collections import defaultdict, Counter
import json
from math import fsum
from pathlib import Path
import sys
import numpy as np
from studies.manage import verify
from studies.cn_cross.experiments.replay import ROOT, REF
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.validation.refill import check
from studies.cn_cross.validation.metrics import (
    performance,
    rolling,
    sharpe,
    BLOCKS,
    DRAWS,
    SEED,
)

PAIRS = ("CH", "CA", "BA", "DQ", "EH", "EC", "CL", "RC", "SB", "PC", "OC")
PERIODS = (("all", 0), ("post", 1217))


def resample(r, block):
    n = len(r)
    rng = np.random.default_rng([SEED, n, block])
    m = (n + block - 1) // block
    idx = rng.integers(n, size=(DRAWS, m))
    lengths = np.full(m, block)
    lengths[-1] = n - (m - 1) * block
    ext = np.concatenate([r, r[:block]])

    def totals(x):
        cs = np.r_[0.0, x.cumsum()]
        return (cs[idx + lengths] - cs[idx]).sum(axis=1)

    samples = []
    for x in ext.T:
        avg = totals(x) / n
        sd = np.sqrt((totals(x * x) - n * avg**2) / (n - 1))
        samples.append(avg / sd * np.sqrt(252))
    observed = ((idx[0, :, None] + np.arange(block)) % n).ravel()[:n]
    samples = np.array(samples)
    np.testing.assert_allclose(samples[:, 0], sharpe(r[observed]), atol=1e-10)
    return samples


def grouped(path):
    d = defaultdict(list)
    for r in read(path):
        d[r["mode"], r["case"]].append(r)
    return d


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert json.loads((root / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    meta = json.loads((root / "design.json").read_bytes())
    checks = read(root / "audit/checks.csv")
    bridge = "G" in meta["policies"]
    pairs = (
        ("GH", "GC", "GL", "GR", "JH", "JC", "JL", "JR", "CL", "CH", "LH", "GJ")
        if bridge
        else PAIRS
    )
    assert len(checks) == (36 if bridge else 72)
    tables = defaultdict(list)
    legs = grouped(root / "audit/legs.csv")
    trades = grouped(root / "audit/trades.csv")
    fixed = {
        (r["symbol"], r["entry"]): r["day50"]
        for r in read(REF / "tw_v1/events.csv")
        if r["status"] == "CLOSED" and float(r["peak_pct"]) >= 50
    }
    assert len(fixed) == 40
    metrics = {}
    matrices = {}
    for c in checks:
        k, m = c["case"], c["mode"]
        book = root / "accounts" / m / k
        data = read(book / "equity_curve.csv")
        summary = json.loads((book / "summary.json").read_bytes())
        orders = read(book / "orders.csv")
        fills = read(book / "adds.csv") if (book / "adds.csv").exists() else []
        nav = np.array([INITIAL] + [float(r["equity"]) for r in data])
        rr = np.diff(nav) / nav[:-1]
        matrices[m, k] = rr
        days = [r["time"][:10] for r in data]
        assert len(rr) == 2417 and days[1216] == "2021-12-31"
        check(sharpe(rr), summary["sharpe"])
        check(nav[-1], summary["final_equity"])
        fees = fsum(float(r["commission"]) for r in orders) + fsum(
            float(r["fee"]) for r in fills
        )
        check(fees, summary.get("all_commission", summary["commission"]))
        usage = np.array([float(r["market_value"]) for r in data]) / nav[1:]
        episode = (
            nav[1 + days.index("2020-03-27")] / nav[1 + days.index("2019-04-08")] - 1
        )
        base = dict(case=k, mode=m)
        for year in range(2017, 2027):
            ys = [j for j, d in enumerate(days) if d.startswith(str(year))]
            tables["years"].append(
                dict(**base, year=year, ret=nav[ys[-1] + 1] / nav[ys[0]] - 1)
            )
        hits = {(t["symbol"], t["entry"]): t for t in trades[m, k]}
        for (s, entry), reach in fixed.items():
            x = hits.get((s, entry))
            alive = bool(x and (not x["exit"] or x["exit"] > reach))
            present = [
                t
                for t in legs[m, k]
                if alive
                and t["symbol"] == s
                and t["entry"] == entry
                and t["day"] <= reach
            ]
            tables["winners"].append(
                dict(
                    **base,
                    symbol=s,
                    entry=entry,
                    reach=reach,
                    hit=int(bool(x)),
                    held=int(alive),
                    layers=len(present),
                    invested=fsum(float(t["amount"]) for t in present),
                    profit=float(x["profit"]) if x else 0.0,
                )
            )
        for period, i in PERIODS:
            attr = dict(**base, period=period)
            day = days[i]
            result = performance(nav[i:], rr[i:])
            windows = rolling(days[i:], rr[i:])
            passed = sum(q > 1 for _, q in windows)
            first = [t for t in trades[m, k] if t["entry"] >= day]
            closed = [t for t in trades[m, k] if t["exit"] >= day]
            added = [r for r in fills if r["day"] >= day and int(r["qty"])]
            money = "profit" if i == 0 else "post"
            by_layer = []
            for j in range(1, 5):
                group = [x for x in legs[m, k] if int(x["layer"]) == j]
                new = [x for x in group if x["day"] >= day]
                profit = fsum(float(t[money]) for t in group)
                by_layer.append(profit)
                tables["layers"].append(
                    dict(
                        **attr,
                        layer=j,
                        buys=len(new),
                        amount=fsum(float(t["amount"]) for t in new),
                        profit=profit,
                        contribution=profit / result["opening"],
                    )
                )
            check(fsum(by_layer), result["end"] - result["opening"])
            sold = Counter(t["reason"] for t in closed)
            row = dict(
                **attr,
                **result,
                hits=passed,
                windows=len(windows),
                rate=passed / len(windows),
                usage=usage[i:].mean(),
                buys=len(first),
                partial=sum(int(t["partial"]) for t in first),
                rejected=sum(
                    r["time"][:10] >= day and r["reason"] == "insufficient_cash"
                    for r in orders
                ),
                added=len(added),
                first_net=by_layer[0],
                add_net=fsum(by_layer[1:]),
                fixed=sold["fixed_stop"],
                closed=len(closed),
                worst5=np.min(nav[i + 5 :] / nav[i:-5] - 1),
                worst20=np.min(nav[i + 20 :] / nav[i:-20] - 1),
                fees=fsum(
                    float(r["commission"]) for r in orders if r["time"][:10] >= day
                )
                + fsum(float(r["fee"]) for r in added),
            )
            metrics[m, k, period] = row
            tables["metrics"].append(row)
        cases = [t for t in tables["winners"] if t["mode"] == m and t["case"] == k]
        tables["risk"].append(
            dict(
                **c,
                episode=episode,
                winners=sum(t["hit"] for t in cases),
                held=sum(t["held"] for t in cases),
                winner_add=sum(t["layers"] >= 2 for t in cases),
                winner_amount=fsum(t["invested"] for t in cases),
                winner_profit=fsum(t["profit"] for t in cases),
                down=sum(
                    int(x["qty"]) > 0 and float(x["fill"]) < float(x["last"])
                    for x in fills
                ),
            )
        )
    for (m, k, p), r in metrics.items():
        r["passes"] = int(
            all(
                metrics[m, k, z]["rate"] >= 0.8 and metrics[m, k, z]["sharpe"] > 1
                for z, _ in PERIODS
            )
            and metrics[m, k, "all"]["drawdown"] >= -0.25
        )
    modes = list(meta["policies"])
    for k in meta["pools"]:
        for p, i in PERIODS:
            mat = np.column_stack([matrices[m, k][i:] for m in modes])
            limits = {}
            for block in BLOCKS:
                samples = resample(mat, block)
                for x, y in pairs:
                    limits[x, y, block] = np.quantile(
                        samples[modes.index(x)] - samples[modes.index(y)],
                        [0.025, 0.975],
                    )
            for x, y in pairs:
                left, right = metrics[x, k, p], metrics[y, k, p]
                attr = dict(case=k, period=p, pair=x + "-" + y)
                delta = {
                    f: left[f] - right[f]
                    for f in (
                        "annual",
                        "sharpe",
                        "drawdown",
                        "usage",
                        "rate",
                        "total",
                        "buys",
                        "rejected",
                        "fees",
                    )
                }
                for block in BLOCKS:
                    lo, hi = limits[x, y, block]
                    tables["paired"].append(
                        dict(**attr, block=block, delta=delta["sharpe"], lo=lo, hi=hi)
                    )
                direct = (
                    left["add_net"] / left["opening"]
                    - right["add_net"] / right["opening"]
                )
                rest = (
                    left["first_net"] / left["opening"]
                    - right["first_net"] / right["opening"]
                )
                check(rest + direct, delta["total"])
                low, high = limits[x, y, 60]
                tables["effects"].append(
                    dict(**attr, **delta, low=low, high=high, direct=direct, other=rest)
                )
        print("comparisons", k, flush=True)
    dest = root / "tables"
    dest.mkdir()
    for name, rows in tables.items():
        write(dest / (name + ".csv"), rows)
        print(name, len(rows))
    print(
        "passing",
        [(m, k) for (m, k, p), x in metrics.items() if p == "all" and x["passes"]],
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
