"""Retrospective choices and paired simultaneous Sharpe bands for a fixed family."""

from bisect import bisect_left

import numpy as np

from studies.cn_cross.validation.metrics import DRAWS, SEED, performance, sharpe
from studies.cn_cross.validation.pyramid_stats import resample

BLOCK = 60
BATCH = 32
LIMIT = 0.30
SCOPE = "同时带仅覆盖本轮事先列入的候选相对基准的差，不涵盖历史试验，仅作敏感性诊断。"


def _summary(r):
    # Include the opening close so the first day's loss counts toward drawdown.
    return performance(np.r_[1.0, np.cumprod(1.0 + r)], r)


def _pick(returns, end):
    best = ""
    info = {}
    count = 0
    for name, r in returns.items():
        current = _summary(r[:end])
        assert np.isfinite(current["sharpe"])
        if current["drawdown"] >= -LIMIT:
            count += 1
            # The first supplied candidate wins an exact tie.
            if not info or current["sharpe"] > info["sharpe"]:
                best, info = name, current
    return best, count, info


def _walk(returns, days, baseline, focus):
    years = range(2022, 2027)
    cuts = [bisect_left(days, f"{y}-01-01") for y in years] + [len(days)]
    assert cuts[0] == 1217 and days[cuts[0] - 1] == "2021-12-31"
    spans = [("fixed", cuts[0], len(days))]
    for year, start, end in zip(years, cuts[:-1], cuts[1:], strict=True):
        assert start < end and days[start][:4] == days[end - 1][:4] == str(year)
        spans.append((str(year), start, end))
    spans.append(("joined", cuts[0], len(days)))
    segments = []
    rows = []
    for period, start, end in spans:
        if period == "joined":
            train_end, chosen, eligible, pre, rank = "", "", None, {}, None
            note = (
                "逐年拼接所选账户的原路径日收益，仅为回顾性评分，未模拟换仓或切换成本。"
            )
            segment = np.concatenate(segments) if len(segments) == len(years) else None
        else:
            train_end = days[start - 1]
            chosen, eligible, pre = _pick(returns, start)
            note = (
                "历史截至训练期末，后段延续所选账户原仓位，按全体路径的后段夏普排名。"
            )
            rank = segment = None
            if chosen:
                test = {k: sharpe(r[start:end]) for k, r in returns.items()}
                assert np.isfinite(list(test.values())).all()
                rank = sorted(test, key=test.get, reverse=True).index(chosen) + 1
                segment = returns[chosen][start:end]
                if period != "fixed":
                    segments.append(segment)
        if segment is None:
            note += "训练期存在无入围方案的情形，未填补收益。"
        post = {} if segment is None else _summary(segment)
        row = dict(
            period=period,
            train_end=train_end,
            start=days[start],
            end=days[end - 1],
            days=end - start,
            eligible=eligible,
            chosen=chosen,
            pre_sharpe=pre.get("sharpe"),
            pre_drawdown=pre.get("drawdown"),
            post_rank=rank,
            post_sharpe=post.get("sharpe"),
            post_annual=post.get("annual"),
            post_drawdown=post.get("drawdown"),
            post_total=post.get("total"),
            baseline=baseline,
            focus=focus,
            note=note,
        )
        for key, ref in [("base", baseline), ("focus", focus)]:
            ref_stats = _summary(returns[ref][start:end])
            for col in ("sharpe", "annual", "drawdown"):
                row[key + "_" + col] = ref_stats[col]
        rows.append(row)
    assert rows[0]["chosen"] == rows[1]["chosen"]
    return rows


def _bands(returns, baseline):
    # Include every trial, even if it would have failed a drawdown filter.
    trials = [k for k in returns if k != baseline]
    assert trials and DRAWS == 5000
    maxima = np.zeros(DRAWS)
    base = sharpe(returns[baseline])
    reference = None
    rows = []
    for offset in range(0, len(trials), BATCH):
        names = trials[offset : offset + BATCH]
        matrix = np.column_stack([returns[baseline], *(returns[k] for k in names)])
        # resample uses the same seed, observation count and block length for
        # each chunk. The baseline is an additional check of draw alignment.
        samples = resample(matrix, BLOCK)
        assert samples.shape == (1 + len(names), DRAWS) and np.isfinite(samples).all()
        if reference is None:
            reference = samples[0].copy()
        else:
            np.testing.assert_array_equal(samples[0], reference)
        for trial, draws in zip(names, samples[1:], strict=True):
            estimate = sharpe(returns[trial])
            delta = estimate - base
            paired = draws - reference
            lo, hi = np.quantile(paired, (0.025, 0.975))
            maxima = np.maximum(maxima, np.abs(paired - delta))
            rows.append(
                dict(
                    trial=trial,
                    base=baseline,
                    sharpe=estimate,
                    base_sharpe=base,
                    delta=delta,
                    low60=lo,
                    high60=hi,
                )
            )
    radius = np.quantile(maxima, 0.95)
    assert np.isfinite(radius)
    for row in rows:
        row.update(
            sim_low=row["delta"] - radius,
            sim_high=row["delta"] + radius,
            radius=radius,
            count=len(trials),
            block=BLOCK,
            draws=DRAWS,
            seed=SEED,
            note=SCOPE,
        )
    return rows


def validate(returns, days, tables, baseline="B_FS", focus="B_F05"):
    """Append seven walk rows and one band per non-baseline path. Caller owns IO."""
    assert baseline in returns and focus in returns and all(returns)
    assert len(days) == 2417 and list(days) == sorted(set(days))
    paths = {name: np.asarray(r, dtype=float) for name, r in returns.items()}
    for r in paths.values():
        assert r.shape == (len(days),) and np.isfinite(r).all() and np.min(r) > -1.0
    tables["walk"].extend(_walk(paths, days, baseline, focus))
    tables["bands"].extend(_bands(paths, baseline))
