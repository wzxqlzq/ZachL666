"""Prespecified diagnostics for fixed-v1. Only training uses neighbours."""

from collections import defaultdict
from bisect import bisect_left
import numpy as np

from .base import write, read, REF
from .run import CASES, perf
from .evaluate import paired
from .diagnose import episode


def vector(job):
    return job["w"], job["stop"], job["policy"]["trail"], job["policy"]["risks"][0]


def training(root, grid, paths, records, days, evidence):
    table = {(x["segment"], x["k"], x["mode"]): x for x in records}

    def pair(k, field, s="train", op=min):
        return op(table[s, k, mode][field] for mode in CASES)

    vec = {k: vector(v) for k, v in grid.items()}
    axes = [sorted(set(x)) for x in zip(*vec.values(), strict=True)]
    assert [len(a) for a in axes] == [3] * 4
    loc = {
        k: np.array([a.index(x) for x, a in zip(v, axes, strict=True)])
        for k, v in vec.items()
    }
    analysis = []
    evidence["stability"] = {}
    hashes = defaultdict(list)
    for k, idx in loc.items():
        near = [a for a, b in loc.items() if abs(b - idx).sum() == 1]
        score = pair(k, "sharpe")
        nd = [pair(j, "sharpe") for j in near]
        median = float(np.median(nd))
        ok = sum(pair(j, "dd", op=max) <= 0.30 for j in near)
        stress_dd = pair(k, "dd", "train_cost", max)
        stress_s = pair(k, "sharpe", "train_cost")
        count = pair(k, "fills")
        stable = bool(
            count >= 40
            and score > 0
            and stress_dd <= 0.30
            and stress_s > 0
            and 3 * ok >= 2 * len(near)
            and median > 0
            and median >= 0.75 * score
        )
        evidence["stability"][k] = stable
        analysis.append(
            dict(
                k=k,
                sharpe=score,
                dd=pair(k, "dd", op=max),
                neighbours=len(near),
                qualified=ok,
                median=median,
                low=min(nd),
                high=max(nd),
                cost_sharpe=stress_s,
                cost_dd=stress_dd,
                min_fills=count,
                stable=stable,
            )
        )
        hashes[tuple(table["train", k, m]["order_hash"] for m in CASES)].append(k)
    write(root / "stability.csv", analysis)
    notes = evidence["checks"]
    notes.update(
        neighbours="stability.csv 按四轴一步相邻，至少三分之二双回撤合格，邻近夏普中位数至少达到本点75%。",
        costs="accounts.csv 的 train_cost 独立重算佣金、最低佣金和滑点翻倍的账户。",
        duplicates=f"{len(grid)} 个标签，双机制完整订单哈希组合 {len(hashes)} 种，原始轨迹见 train。",
    )
    folds = []
    for year in [2013, 2014, 2015]:
        a = bisect_left(days, str(year))
        b = bisect_left(days, str(year + 1))
        assert days[a - 1][:4] < str(year) == days[a][:4] == days[b - 1][:4]

        def stats(k, a=a):
            x = [perf(v[: a + 1]) for v in paths[k]]
            return (
                min(r["sharpe"] for r in x),
                max(r["dd"] for r in x),
                min(r["cagr"] for r in x),
            )

        fit = {k: stats(k) for k in grid}
        valid = [k for k in fit if fit[k][1] <= 0.30 and fit[k][0] > 0]
        picked = min(
            valid, key=lambda k: (-fit[k][0], -fit[k][2], fit[k][1], k), default=""
        )
        notes[str(year)] = (
            f"截至 {days[a - 1]}，合格 {len(valid)}，前缀最优 {picked or '无'}，次年原路径只作诊断，见 folds.csv。"
        )
        for k in grid:
            for m, x in zip(CASES, paths[k], strict=True):
                folds.append(
                    dict(
                        year=year,
                        k=k,
                        mode=m,
                        selected=int(k == picked),
                        fit_end=days[a - 1],
                        fit_sharpe=fit[k][0],
                        fit_dd=fit[k][1],
                        **perf(x[a : b + 1]),
                    )
                )
    write(root / "folds.csv", folds)


def report(root, jobs, records, paths, stages, evidence, work):
    notes = dict(
        pit="按冻结历史周名单和当时有效成分执行，日线按指定截止日切片。成交逐笔回查信号、初始风险和资金上限。",
        orders="各段目录为订单及价格，开盘前定量，涨停拒买跌停拒卖。accounts.csv 包含未成、部分成交和费用。",
        accounting=f"按成交、持仓、权益和现金独立核账，最大差额 {max(r['max_error'] for r in records):.3g} 元。",
        exceptions="无计算失败。早期权益和税费存在近似，代理权益次数见 approx。日线不重建队列。",
    )
    evidence.update(checks=notes, checks_passed=True)
    annual = []
    risk = []
    for tag, u in paths.items():
        days = stages[tag]
        for k, pair in u.items():
            for mode, nav in zip(CASES, pair, strict=True):
                roll = nav[252:] / nav[:-252] - 1
                dd = episode(days, nav)
                if dd["recovery"] == "至训练末未恢复":
                    dd["recovery"] = "段末未恢复"
                risk.append(
                    dict(
                        segment=tag,
                        k=k,
                        mode=mode,
                        **dd,
                        worst=min(roll),
                        positive=np.mean(roll > 0),
                    )
                )
                for y in sorted({int(d[:4]) for d in days}):
                    a, b = [bisect_left(days, str(i)) for i in (y, y + 1)]
                    annual.append(
                        dict(
                            segment=tag, k=k, mode=mode, year=y, **perf(nav[a : b + 1])
                        )
                    )
    write(root / "annual.csv", annual)
    write(root / "risk.csv", risk)
    grid = {k: v for k, v in jobs.items() if k not in ("baseline", "B", "C")}
    if work["stage"] == "train":
        training(root, grid, paths["train"], records, stages["train"], evidence)
    if work["stage"] != "test":
        return
    (winner,) = grid
    comp = [(winner, k) for k in ("baseline", "B", "C")]
    dif = paired(paths["test"], comp)
    write(
        root / "comparison.csv",
        [dict(k=k, other=o, mode=m, **r) for (k, o, m), r in dif.items()],
    )
    bench = read(REF / "live/curves.csv")
    dates = stages["test"]
    j = next(j for j, r in enumerate(bench) if r["day"] == dates[0])
    sample = bench[j - 1 : j + len(dates)]
    assert j > 0 and [z["day"] for z in sample[1:]] == dates
    etf = np.array([float(z["510500"]) for z in sample])
    write(
        root / "benchmark.csv",
        [dict(k="510500", mode="ETF", **perf(etf))]
        + [
            dict(k=k, mode=m, **perf(x))
            for k, a in paths["test"].items()
            for m, x in zip(CASES, a, strict=True)
        ],
    )
    np.save(root / "benchmark.npy", etf / etf[0])
    notes.update(
        stress="accounts.csv 的 test_cost 和 early，重算成本及2010年7月起点，仅诊断。",
        annual="annual.csv 只按日收益切片，末年不完整。",
        benchmark="benchmark.csv 中证500 ETF含息与各账户按前收至截止日对齐。",
        recovery="risk.csv 峰值、谷底及恢复日。",
        rolling="risk.csv 最差滚动252日及盈利窗口比例。",
        turnover="accounts.csv 成交额除以前日净值，双边折半、年化。",
        concentration="accounts.csv 逐日最大持仓市值占净值。",
        uncertainty="comparison.csv 同步60日循环区块，5000次，6项同时95%区间。非盲测。",
    )
