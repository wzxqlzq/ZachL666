"""Fixed cash allocations. Each sleeve pays its own costs and uses its own cash."""

import gc
import json
import sys
import gzip
from collections import defaultdict
from pathlib import Path
from hashlib import sha256
from unittest.mock import patch
import numpy as np
from studies.mining import validate, workload
from . import fixed_replay as original
from .fixed_replay import replay as single, CASH
from .fixed_setup import KEY as FIRST
from .base import ROOT, REF, ID, load, write, dump, as_scalar, guard, check
from .fixed_checks import report
from .run import CASES, perf

KEY = "turtle_sleeves"


def configure():
    slot = Path("studies/cn_timesplit/mining")
    p = load(slot / (FIRST + ".json"))
    p.update(
        hypothesis="固定A与C两本独立账户。两者在不同行情中风险表现不同，考察分散规则能否兼顾绝对夏普和回撤约束。只分配一次本金，不再调权。曾见过旧策略各段数据和前两轮结果，证据用于模拟观察。",
        failure="双轨任一正式区间回撤超30%或核账失败即拒绝，历史较低净夏普至少0.80。全程提前起跑及测试成本加倍也须双回撤不超30%、较低夏普为正。拒绝后不递补。",
        universe="原A沪深300每周八只和原C每周十只各按原规则。原A主对照，B、C旁列，均不入围。仅在最初分资，无调仓，无跨账转移或订单净额合并。",
        stability="每轨训练至少40笔且较低净夏普为正。相邻资金分配档双回撤均合格，邻点较低夏普中位数为正且不低于本档75%。成本加倍双回撤过关且较低净夏普为正。扩窗只作诊断。",
        stress="独立子账户倍增佣金、最低费及滑点。训练否决条件见稳定性。历史测试翻倍成本和2010年7月提前起跑检查均为否决项。同步60日循环块5000次，三个对照六个夏普差的同时区间。",
        trial_budget=3,
    )
    p["code"].append("experiments/fixed_mix.py")
    p["candidates"] = {}
    for pct in (40, 50, 60):
        funded = {}
        for key, weight in (("A", pct), ("C", 100 - pct)):
            leg = p["baseline"][key]
            funded[key] = dict(
                leg, policy=dict(leg["policy"], initial=CASH * weight / 100)
            )
        p["candidates"][f"Mix{pct}"] = dict(legs=funded)
    validate(p)
    dump(slot / (KEY + ".json"), p)


def sleeve(m, job, x):
    spec = job["policy"]
    initial = spec["initial"]
    book = m.Single(m, x, spec, m.pools[job["pool"]])
    assert job["w"] == 55 and job["n"] == 20 and not x.hindsight
    m.v.ready = m.ready[55]

    def levels(s, i):
        hi, lo, n = m.level(s, i, 55, 20)
        return hi, lo, n * (job["stop"] / 2)

    m.v.levels = levels
    values = []

    def stream():
        for event in m.cal:
            yield event
            a = book.account
            values.append({s: a.marks[s] * v.shares for s, v in a.positions.items()})
            assert abs(sum(values[-1].values()) - book.daily[-1]["mv"]) < 1e-5

    book.run(stream())
    chk = m.p.audit(m.v, book.daily, book.orders, m.schedule, initial=initial)
    nav = np.array([initial] + [d["nav"] for d in book.daily])
    assert not book.frozen and min(nav) > 0 and chk["max_error"] < 1e-5
    assert abs(nav[-1] - initial - sum(r["net"] for r in book.done)) < 1e-4
    assert chk["fills"] == sum(o["qty"] > 0 for o in book.orders)
    for o in book.orders:
        s = o["symbol"]
        i = m.v.ix[o["day"]]
        ix = m.v.ix[o["signal"]]
        assert 120 <= ix < i and o["reason"] != "add"
        if not o["qty"]:
            continue
        assert o["price"] == m.v.px[s][i, 0]
        if o["side"] == "BUY":
            assert s in book.pool[i] and s in book.pool[ix] and o["price"] <= o["limit"]
            hi, _, at = m.level(s, ix, 55, 20)
            assert m.v.px[s][ix, 3] > hi
            for j, e in sorted(m.v.events[s].items()):
                if ix < j <= i:
                    at *= float(e["multiplier"])
            assert abs(at * job["stop"] - 2 * o["atr"]) < 1e-7
            base = min(nav[i - 120], nav[ix - 119])
            assert o["qty"] * o["limit"] <= base * spec["caps"][0] + 1e-4
            assert o["qty"] * 2 * o["atr"] <= base * spec["risks"][0] + 1e-4
    return nav, book, chk, values


def combined(m, job, x, mode, label, store):
    if "legs" not in job:
        return single(m, job, x, mode, label, store)
    accounts = {k: sleeve(m, v, x) for k, v in job["legs"].items()}
    nav = accounts["A"][0] + accounts["C"][0]
    assert nav[0] == CASH
    shares = accounts["A"][0][1:] / nav[1:]
    big = []
    exposure = []
    overlaps = 0
    for i in range(len(m.days)):
        total = defaultdict(float)
        equity = 0
        for _, book, _, values in accounts.values():
            d = book.daily[i]
            equity += d["cash"] + d["receivable"]
            for s, v in values[i].items():
                total[s] += v
        assert abs(equity + sum(total.values()) - nav[i + 1]) < 1e-5
        big.append(max(total.values(), default=0) / nav[i + 1])
        exposure.append(sum(total.values()) / nav[i + 1])
        overlaps += int(bool(set(accounts["A"][3][i]) & set(accounts["C"][3][i])))
    tape = {k: b.orders for k, (_, b, _, _) in accounts.items()}
    payload = json.dumps(
        tape, default=as_scalar, sort_keys=True, separators=(",", ":")
    ).encode()
    if store:
        with gzip.open(
            store / (label + "_" + mode + ".json.gz"), "xb", compresslevel=2
        ) as f:
            f.write(payload)
        with gzip.open(
            store / (label + "_" + mode + "_daily.json.gz"),
            "xt",
            encoding="utf-8",
            compresslevel=2,
        ) as f:
            json.dump(
                {k: b.daily for k, (_, b, _, _) in accounts.items()},
                f,
                default=as_scalar,
            )
    orders = tape["A"] + tape["C"]
    agg = defaultdict(set)
    for r in orders:
        if r["qty"]:
            agg[r["day"], r["symbol"]].add(r["side"])
    MIX.append(
        dict(
            segment=CURRENT + (("_cost") if store is None else ""),
            k=label,
            mode=mode,
            a_start=accounts["A"][0][0] / CASH,
            a_end=shares[-1],
            a_min=min(shares),
            a_max=max(shares),
            overlap_days=overlaps,
            opposite=sum(len(v) > 1 for v in agg.values()),
            a_final=accounts["A"][0][-1],
            c_final=accounts["C"][0][-1],
        )
    )
    return nav, dict(
        **perf(nav),
        fills=sum(o["qty"] > 0 for o in orders),
        orders=len(orders),
        unfilled=sum(o["qty"] == 0 for o in orders),
        partial=sum(0 < o["qty"] < o["submitted"] for o in orders),
        max_error=max(chk["max_error"] for _, _, chk, _ in accounts.values()),
        exposure=np.mean(exposure),
        max_weight=max(big),
        turnover=sum(o["amount"] / nav[m.v.ix[o["day"]] - 120] for o in orders)
        * 126
        / len(m.days),
        fees=sum(
            o[k]
            for o in orders
            for k in ("stamp", "commission", "transfer", "slippage")
        ),
        actions=sum(chk["actions"] for _, _, chk, _ in accounts.values()),
        conversions=sum(len(b.conversions) for _, b, _, _ in accounts.values()),
        approx=sum(
            e["source"] == "proxy" and i > 120 and s in b.daily[i - 121]["holdings"]
            for s, events in m.v.events.items()
            for i, e in events.items()
            if i >= 120
            for _, b, _, _ in accounts.values()
        ),
        order_hash=sha256(payload).hexdigest(),
        nav_hash=sha256(nav.tobytes()).hexdigest(),
    )


MIX = []
CURRENT = ""


def train(root, days, paths, records, grid, ev):
    names = list(grid)
    t = {(r["segment"], r["k"], r["mode"]): r for r in records}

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
        stable = bool(
            metric(k) > 0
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
        neighbours="stability.csv 单轴上下相邻，要求邻点双回撤达标。",
        costs="train_cost 为双倍佣金最低费与滑点。",
        duplicates=f"三档不同的双轨订单路径共 {uniq} 种。",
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
    global CURRENT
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
    for k, v in grid.items():
        for sym, leg in v["legs"].items():
            old = controls[sym]
            assert dict(leg, policy=dict(leg["policy"], initial=CASH)) == old
        assert v["legs"]["A"]["policy"]["initial"] == CASH * int(k[3:]) / 100
    jobs.update(baseline=controls["A"], B=controls["B"], C=controls["C"])
    stages = dict(w["dates"])
    if w["stage"] == "test":
        stages["early"] = [
            d
            for d in load(REF / "fixedcalendar/fixed_dates.json")
            if "2010-07-05" <= d <= stages["test"][-1]
        ]
    records, paths = [], {}
    ev = dict(scope_sha256=w["scope_sha256"], segments={})
    with patch.object(original, "replay", combined):
        for tag, days in stages.items():
            CURRENT = tag
            out = original.segment(
                root, tag, days, jobs, records, paths, tag in ("train", "test")
            )
            if tag != "early":
                ev["segments"][tag] = out
            gc.collect()
    write(root / "accounts.csv", records)
    write(root / "mix.csv", MIX)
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
        dict(w, stage="mix_training") if w["stage"] == "train" else w,
    )
    if w["stage"] == "train":
        train(root, stages["train"], paths["train"], records, grid, ev)
    if w["stage"] == "test":
        ev["checks"]["stress"] = (
            "两本独立账按初始配置分资。提前起点及加倍交易成本均要求最大回撤不超过30%、夏普为正。"
        )
        ev["checks_passed"] = all(
            r["dd"] <= 0.3 and r["sharpe"] > 0 and r["fills"] > 0
            for r in records
            if r["k"] in grid and r["segment"] in ("test_cost", "early")
        )
    dump(root / "evidence.json", ev)
    print("audit", len(records), max(r["max_error"] for r in records))


if __name__ == "__main__":
    if sys.argv[1:] == ["--register"]:
        configure()
    else:
        run(*map(Path, sys.argv[1:]))
