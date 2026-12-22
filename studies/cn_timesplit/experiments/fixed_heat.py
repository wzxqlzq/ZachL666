"""Independently registered portfolio risk study with fixed entry and exit signals."""

import sys
import gc
import gzip
import json
from pathlib import Path
import numpy as np

from studies.mining import validate, workload
from .base import load, dump, write, ID, ROOT, REF, guard, check
from .fixed_setup import KEY as FIRST
from .fixed_replay import segment, CASH
from .fixed_checks import report
from .run import CASES, perf

KEY = "turtle_heat"
SIZES = (3, 4, 5, 6, 7)


def configure():
    f = Path("studies/cn_timesplit/mining")
    p = load(f / (FIRST + ".json"))
    old = p["baseline"]["B"]
    p["hypothesis"] = (
        "同一周八只和固定的旧B信号、单笔下单规则，在持仓到止损的合计风险过高时限制新单并主动减仓，检验能否控制集中回撤且保留趋势收益。见过前轮结果，预先限制为一个组合变量，不调整突破或退出。"
    )
    p["universe"] = (
        "冻结沪深300 cap80 周八只。旧A作为正式基准，旧B为无组合预算配对对照，C另列。"
    )
    p["candidates"] = {
        f"Heat{x}": dict(old, policy=dict(old["policy"], budget=x / 100, active=True))
        for x in SIZES
    }
    p["trial_budget"] = len(SIZES)
    p["stability"] = (
        "训练双机制各至少40笔成交、净夏普为正。与无预算B对照净值均不同且两轨各有预算约束单或预算减仓。相邻一档（边界单侧）均双回撤合格，邻近较低夏普中位数为正且不低于本档75%。扩窗只诊断。"
    )
    p["code"].append("experiments/fixed_heat.py")
    validate(p)
    dump(f / (KEY + ".json"), p)


def heat_record(root, paths, tag, days):
    stats = []
    for k, arr in paths[tag].items():
        if not k.startswith("Heat"):
            continue
        for mode, x in zip(CASES, arr, strict=True):
            with gzip.open(root / tag / f"{k}_{mode}.json.gz", "rt") as src:
                rows = json.load(src)
            risk = sum(r["reason"] == "budget" for r in rows)
            trim = [r for r in rows if r["reason"] == "reduce_budget" and r["qty"]]
            if tag != "train":
                with gzip.open(root / tag / f"{k}_{mode}_daily.json.gz", "rt") as src:
                    daily = json.load(src)
                assert len(daily) == len(days)
                for i, r in enumerate(daily):
                    assert (
                        r["request_risk"]
                        <= max(x[i] * int(k[4:]) / 100 - r["used_risk"], 0) + 1e-5
                    )
            stats.append(
                dict(
                    segment=tag,
                    k=k,
                    mode=mode,
                    limited=risk,
                    reductions=len(trim),
                    sold=sum(r["amount"] for r in trim),
                )
            )
    return stats


def train(root, days, paths, records, stats, grid, ev):
    names = list(grid)
    t = {(r["segment"], r["k"], r["mode"]): r for r in records}
    a = {(r["k"], r["mode"]): r for r in stats}

    def metric(k, f="sharpe", tag="train"):
        return (max if f == "dd" else min)(t[tag, k, m][f] for m in CASES)

    ev["stability"] = {}
    analysis = []
    for i, k in enumerate(names):
        near = [n for j, n in enumerate(names) if abs(j - i) == 1]
        nd = [metric(x) for x in near]
        median = float(np.median(nd))
        ok = sum(metric(x, "dd") <= 0.30 for x in near)
        cost_s = metric(k, tag="train_cost")
        cost_d = metric(k, "dd", "train_cost")
        count = metric(k, "fills")
        change = all(
            t["train", k, m]["nav_hash"] != t["train", "B", m]["nav_hash"]
            and a[k, m]["limited"] + a[k, m]["reductions"] > 0
            for m in CASES
        )
        stable = bool(
            change
            and metric(k) > 0
            and count >= 40
            and cost_s > 0
            and cost_d <= 0.30
            and ok == len(near)
            and median > 0
            and median >= 0.75 * metric(k)
        )
        ev["stability"][k] = stable
        analysis.append(
            dict(
                k=k,
                sharpe=metric(k),
                dd=metric(k, "dd"),
                neighbours=len(near),
                qualified=ok,
                median=median,
                low=min(nd),
                high=max(nd),
                cost_sharpe=cost_s,
                cost_dd=cost_d,
                min_fills=count,
                stable=stable,
            )
        )
    write(root / "stability.csv", analysis)
    notes = ev["checks"]
    uniq = len({tuple(t["train", k, m]["order_hash"] for m in CASES) for k in names})
    notes.update(
        neighbours="stability.csv 单轴上下相邻，要求邻点双回撤达标且预算有效。",
        costs="train_cost 为双倍佣金最低费与滑点。",
        duplicates=f"五档不同的双轨订单路径共 {uniq} 种。",
    )
    folds = []
    for y in range(2013, 2016):
        i, j = [int(np.searchsorted(days, str(t))) for t in (y, y + 1)]
        score = {}
        for k in names:
            v = [perf(x[: i + 1]) for x in paths[k]]
            score[k] = (
                min(z["sharpe"] for z in v),
                max(z["dd"] for z in v),
                min(z["cagr"] for z in v),
            )
        eligible = [k for k, (s, d, g) in score.items() if d <= 0.30 and s > 0]
        lead = min(
            eligible,
            key=lambda k: (-score[k][0], -score[k][2], score[k][1], k),
            default="",
        )
        notes[str(y)] = (
            f"截至 {days[i - 1]}，{len(eligible)} 项合格，{lead or '空缺'}，仅作诊断。"
        )
        for k in names:
            for m, x in zip(CASES, paths[k], strict=True):
                folds.append(
                    dict(
                        year=y,
                        k=k,
                        mode=m,
                        selected=int(k == lead),
                        fit_end=days[i - 1],
                        fit_sharpe=score[k][0],
                        fit_dd=score[k][1],
                        **perf(x[i : j + 1]),
                    )
                )
    write(root / "folds.csv", folds)


def run(root, ref):
    guard(root, ref)
    assert load(root / "scope.json")["round"] == KEY
    w = workload(ID, root.name)
    assert tuple(w["execution"]) == CASES and w["capital"] == CASH
    for k, h in load(REF / "fixedcalendar/fixed_sources.json").items():
        if k in ("004", "005"):
            check(ROOT / k, h)
    jobs = dict(w["accounts"])
    controls = jobs.pop("baseline")
    grid = jobs.copy()
    for k, job in grid.items():
        assert job == dict(
            controls["B"],
            policy=dict(controls["B"]["policy"], budget=int(k[4:]) / 100, active=True),
        )
    jobs.update(baseline=controls["A"], B=controls["B"], C=controls["C"])
    stages = dict(w["dates"])
    if w["stage"] == "test":
        stages["early"] = [
            d
            for d in load(REF / "fixedcalendar/fixed_dates.json")
            if "2010-07-05" <= d <= stages["test"][-1]
        ]
    records, paths, stats = [], {}, []
    ev = dict(scope_sha256=w["scope_sha256"], segments={})
    for tag, days in stages.items():
        out = segment(root, tag, days, jobs, records, paths, tag in ("train", "test"))
        stats += heat_record(root, paths, tag, days)
        if tag != "early":
            ev["segments"][tag] = out
        gc.collect()
    write(root / "accounts.csv", records)
    write(root / "budget.csv", stats)
    np.savez_compressed(
        root / "curves.npz",
        **{f"{s}_{k}": np.array(v) for s, u in paths.items() for k, v in u.items()},
    )
    report(
        root,
        jobs,
        records,
        paths,
        stages,
        ev,
        dict(w, stage="budget_training") if w["stage"] == "train" else w,
    )
    if w["stage"] == "train":
        train(root, stages["train"], paths["train"], records, stats, grid, ev)
    dump(root / "evidence.json", ev)
    print("audit", len(records), max(r["max_error"] for r in records))


if __name__ == "__main__":
    if sys.argv[1:] == ["--register"]:
        configure()
    else:
        run(*map(Path, sys.argv[1:]))
