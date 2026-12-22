"""Audit every independent single-holding exclusion and compare with both parent books."""

from collections import defaultdict
import json
from pathlib import Path
from statistics import median
import sys
from zipfile import ZipFile
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.omit import check9
from studies.cn_cross.validation.refill import Inputs, audit, check
from studies.cn_cross.validation.metrics import performance, rolling

PIN10 = "e9530ffaf3055c02e5046f326055294a743684794d5635cd50e55157a9fb5487"


def reduce_rows(rows):
    group = defaultdict(list)
    for x in rows:
        group[x["period"], x["case"]].append(x)
    output = []
    for (period, k), data in group.items():
        lo, hi = sorted(data, key=lambda t: t["impact"])[:: len(data) - 1]
        output.append(
            dict(
                period=period,
                case=k,
                n=len(data),
                open_n=sum(t["status"] == "OPEN" for t in data),
                direct_up=sum(t["direct"] > 0 for t in data),
                positive=sum(t["impact"] > 0 for t in data),
                reverse=sum(t["impact"] * t["direct"] < 0 for t in data),
                higher=sum(t["impact_sh"] > 0 for t in data),
                flips=sum(t["flip"] for t in data),
                flips_sh=sum(t["flip_sh"] for t in data),
                base_gap=data[0]["base_gap"],
                base_gap_sh=data[0]["base_gap_sh"],
                min_sh=min(t["gap_sh"] for t in data),
                max_sh=max(t["gap_sh"] for t in data),
                median=median(t["impact"] for t in data),
                worst=lo["impact"],
                worst_symbol=lo["symbol"],
                worst_day=lo["add_day"],
                best=hi["impact"],
                best_symbol=hi["symbol"],
                best_day=hi["add_day"],
            )
        )
    return output


def run(src, previous, out, data):
    assert __debug__ and out.resolve().parent == ROOT.resolve() and not out.is_symlink()
    assert json.loads((out / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    check9(src)
    assert (
        previous == ROOT / "010"
        and digest(previous / "CSI300_refill_stress.zip") == PIN10
    )
    with ZipFile(previous / "CSI300_refill_stress.zip") as z:
        hashes = {
            p: sha
            for sha, p in [
                line.split("  ", 1)
                for line in z.read("SHA256SUMS").decode().splitlines()
            ]
        }
    metadata = json.loads((out / "design.json").read_bytes())
    v = Inputs(out, data)
    days = v.days[120:]
    assert len(days) == 2417 and days[1216] == "2021-12-31"
    parent = {
        (r["case"], r["mode"], r["period"]): r for r in read(src / "tables/metrics.csv")
    }
    targets = [
        r
        for r in read(src / "audit/trades.csv")
        if r["mode"] == "refill" and r["add_day"]
    ]
    tickets = read(out / "cases.csv")
    assert (
        len(tickets) == 145
        and [dict(id=f"{i:03}", **t) for i, t in enumerate(targets, 1)] == tickets
    )
    report = []
    details = []
    hits = 0
    curves = {
        k: read(src / "accounts/refill" / k / "equity_curve.csv")
        for k in metadata["pools"]
    }
    for t in tickets:
        k = t["case"]
        folder = out / "accounts" / t["id"]
        blocked = t["symbol"], t["entry"]
        rows, checks = audit(
            folder, "refill", k, v, v.pools[metadata["pools"][k]], omit=blocked
        )
        report.append(dict(id=t["id"], **checks))
        leg = next(x for x in rows if (x["symbol"], x["entry"]) == blocked)
        assert leg["added"] == leg["attempts"] == 0 and leg["initial"] == int(
            t["initial"]
        )
        assert leg["exit"] == t["exit"] and leg["target"] == int(t["target"])
        check(leg["profit"], t["first"])
        curve = read(folder / "equity_curve.csv")
        anchor = curves[k]
        first = next(
            i
            for i, (r, b) in enumerate(zip(anchor, curve, strict=True))
            if r["equity"] != b["equity"]
        )
        assert days[first] == t["add_day"] and anchor[:first] == curve[:first]

        def outlay(folder):
            return sum(
                float(x["fill"]) * int(x["qty"]) + float(x["fee"])
                for x in read(folder / "refills.csv")
                if x["day"] == t["add_day"] and int(x["qty"]) > 0
            )

        check(
            float(curve[first]["cash"]) - float(anchor[first]["cash"]),
            outlay(src / "accounts/refill" / k) - outlay(folder),
        )
        if blocked == ("600025.SSE", "2023-09-15"):
            for name in (
                "equity_curve",
                "signals",
                "trades",
                "orders",
                "entitlements",
                "refills",
            ):
                assert (
                    digest(folder / (name + ".csv"))
                    == hashes[f"accounts/skip/{k}/{name}.csv"]
                )
            hits += 1
        nav = np.array([INITIAL] + [float(x["equity"]) for x in curve])
        returns = np.diff(nav) / nav[:-1]
        summary = json.loads((folder / "summary.json").read_bytes())
        check(summary["final_equity"], nav[-1])
        rec = []
        for p, i in (("all", 0), ("post", 1217)):
            base = parent[k, "base", p]
            full = parent[k, "refill", p]
            metrics = performance(nav[i:], returns[i:])
            if i == 0:
                check(metrics["sharpe"], summary["sharpe"])
                check(metrics["drawdown"] * 100, summary["max_drawdown_pct"])
            windows = rolling(days[i:], returns[i:])
            rate = sum(x > 1 for _, x in windows) / len(windows)
            impact = (float(full["end"]) - float(full["opening"])) - (
                metrics["end"] - metrics["opening"]
            )
            direct = float(t["extra"] if i == 0 else t["extra_post"])
            gap_sh = metrics["sharpe"] - float(base["sharpe"])
            gap = metrics["total"] - float(base["total"])
            orig_sh = float(full["sharpe"]) - float(base["sharpe"])
            orig = float(full["total"]) - float(base["total"])
            rec.append(
                dict(
                    id=t["id"],
                    case=k,
                    period=p,
                    symbol=t["symbol"],
                    entry=t["entry"],
                    status=t["status"],
                    add_day=t["add_day"],
                    wait=v.ix[t["add_day"]] - v.ix[t["entry"]],
                    initial=int(t["initial"]),
                    added=int(t["added"]),
                    fraction0=float(t["fraction0"]),
                    fraction1=float(t["fraction1"]),
                    cost=float(t["cost"]),
                    direct=direct,
                    impact=impact,
                    indirect=impact - direct,
                    impact_sh=orig_sh - gap_sh,
                    base_gap_sh=orig_sh,
                    base_gap=orig,
                    gap_sh=gap_sh,
                    gap=gap,
                    flip=int(orig * gap < 0),
                    flip_sh=int(orig_sh * gap_sh < 0),
                    rate=rate,
                    **metrics,
                )
            )
        passed = int(
            rec[0]["drawdown"] >= -0.25
            and all(r["sharpe"] > 1 and r["rate"] >= 0.8 for r in rec)
        )
        details.extend(dict(**x, passes=passed) for x in rec)
        if len(report) % 20 == 0:
            print(len(report), flush=True)
    assert hits == 3
    main = [r for r in details if r["period"] == "all"]
    assert len(main) == 145
    grouped = []
    for field, groups in (
        (
            "fraction0",
            [(0, 0.1, "低于10%"), (0.1, 0.5, "10%至不足50%"), (0.5, 1, "50%及以上")],
        ),
        ("wait", [(1, 6, "1至5日"), (6, 21, "6至20日"), (21, 10000, "21日及以上")]),
    ):
        for a, b, label in groups:
            subset = [r for r in main if a <= r[field] < b]
            if not subset:
                continue
            grouped.append(
                dict(
                    dimension="首笔满足率" if field == "fraction0" else "等待交易日",
                    bucket=label,
                    n=len(subset),
                    closed=sum(t["status"] == "CLOSED" for t in subset),
                    positive=sum(t["impact"] > 0 for t in subset),
                    profit=sum(t["direct"] > 0 for t in subset),
                    median=median(t["impact"] for t in subset),
                    med_direct=median(t["direct"] for t in subset),
                    higher=sum(t["impact_sh"] > 0 for t in subset),
                )
            )
    assert sum(r["n"] for r in grouped) == 290
    dest = out / "tables"
    dest.mkdir()
    write(dest / "checks.csv", report)
    write(dest / "detail.csv", details)
    write(dest / "summary.csv", reduce_rows(details))
    write(dest / "groups.csv", grouped)
    print(
        "checks",
        len(report),
        "peak error",
        max(r["max_error"] for r in report),
        "passes",
        sum(r["passes"] for r in main),
    )
    for field in ("trades", "orders", "attempts", "fills", "days"):
        print(field, sum(r[field] for r in report))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
