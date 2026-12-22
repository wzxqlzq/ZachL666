"""Matched contrasts and retrospective rank persistence for the 2**6 grid.

Every contrast includes all 64 paths to keep the other factors balanced.
Only the training window applies the 30% drawdown screen when selecting a
configuration. Monthly or annual account switching is never simulated here.
"""

from bisect import bisect_left
from itertools import combinations

import numpy as np

from studies.cn_cross.validation.metrics import DRAWS, performance, sharpe
from studies.cn_cross.validation.pyramid_stats import PERIODS, resample


# G bits go from left to right, with the first factor as the most significant bit.
FACTORS = (
    ("首仓资金", "12%", "18%"),
    ("加仓资金", "2%", "5%"),
    ("首仓风险", "0.35%", "0.75%"),
    ("加仓风险", "0.10%", "0.25%"),
    ("首仓止损", "2N", "3N"),
    ("加仓止损", "1N", "2N"),
)
MODES = tuple(f"G{i:06b}" for i in range(64))
LIMIT = 0.30
BLOCK = 60


def _contrasts(case, period, r):
    """Return high minus low means, or the unscaled 11−10−01+00 difference."""
    scores = sharpe(r)
    draws = resample(r, BLOCK)
    assert draws.shape == (64, DRAWS) and DRAWS == 5000
    assert np.isfinite(scores).all() and np.isfinite(draws).all()
    signs = np.array([[1 if b == "1" else -1 for b in m[1:]] for m in MODES])
    index = np.arange(64)
    for order in (1, 2):
        for axes in combinations(range(6), order):
            # Match configurations after fixing all the other four or five bits.
            flips = [1 << (5 - i) for i in axes]
            mask = sum(flips)
            base = index[(index & mask) == 0]
            if order == 1:
                differences = scores[base + mask] - scores[base]
            else:
                differences = (
                    scores[base + mask]
                    - scores[base + flips[0]]
                    - scores[base + flips[1]]
                    + scores[base]
                )
            count = len(base)
            weights = signs[:, axes].prod(axis=1) / count
            effect = float(weights @ scores)
            np.testing.assert_allclose(effect, differences.mean(), atol=1e-12)
            lo, hi = np.quantile(weights @ draws, [0.025, 0.975])
            yield dict(
                case=case,
                period=period,
                kind="main" if order == 1 else "interaction",
                factor="×".join(FACTORS[i][0] for i in axes),
                change=" × ".join(f"{FACTORS[i][1]}→{FACTORS[i][2]}" for i in axes),
                pairs=count,
                positive=int(np.count_nonzero(differences > 0)),
                sharpe=effect,
                low60=lo,
                high60=hi,
            )


def _choose(r):
    """Resolve an exact Sharpe tie in ascending six-bit code order."""
    levels = np.vstack((np.ones(r.shape[1]), (1 + r).cumprod(axis=0)))
    drawdowns = (levels / np.maximum.accumulate(levels, axis=0) - 1).min(axis=0)
    scores = sharpe(r)
    assert np.isfinite(scores).all()
    eligible = np.flatnonzero(drawdowns >= -LIMIT)
    if not len(eligible):
        return None, 0, None, None
    j = eligible[np.argmax(scores[eligible])]
    return j, len(eligible), scores[j], drawdowns[j]


def _performance(r):
    return performance(np.r_[1.0, (1 + r).cumprod()], r)


def _split(case, r, days):
    # Carry forward the original account positions, including across the split.
    years = range(2022, 2027)
    bounds = [bisect_left(days, f"{y}-01-01") for y in years] + [len(days)]
    cut = bounds[0]
    assert cut == 1217 and days[cut - 1] == "2021-12-31"
    j, count, pre, dd = _choose(r[:cut])
    ranking = np.argsort(-sharpe(r[cut:]), kind="stable")
    post = _performance(r[cut:, j]) if j is not None else {}
    row = dict(
        case=case,
        eligible_pre=count,
        chosen=MODES[j] if j is not None else "",
        pre_sharpe=pre,
        pre_drawdown=dd,
        post_rank=ranking.tolist().index(j) + 1 if j is not None else None,
        post_sharpe=post.get("sharpe"),
        post_annual=post.get("annual"),
        post_drawdown=post.get("drawdown"),
        best_post=MODES[ranking[0]],
    )
    # Stitched returns inherit each selected account's own prior holdings. No
    # changeover costs or reconciliation of stock lots across years are modeled.
    segments = []
    for year, start, end in zip(years, bounds[:-1], bounds[1:], strict=True):
        assert start < end and days[start][:4] == days[end - 1][:4] == str(year)
        selected, n, _, _ = _choose(r[:start])
        row[f"chosen_{year}"] = MODES[selected] if selected is not None else ""
        row[f"eligible_{year}"] = n
        if selected is not None:
            segments.append(r[start:end, selected])
    assert row["chosen_2022"] == row["chosen"]
    exp = {}
    if len(segments) == len(years):
        joined = np.concatenate(segments)
        assert len(joined) == len(days) - cut
        exp = _performance(joined)
    row.update(
        exp_sharpe=exp.get("sharpe"),
        exp_annual=exp.get("annual"),
        exp_drawdown=exp.get("drawdown"),
        note="逐年拼接各自原账户收益，仅作回顾性评分，未模拟实际换仓",
    )
    return row


def analyze(case, returns, tables, days):
    """Append 42 contrasts and one split diagnostic for one portfolio."""
    assert __debug__ and case in tuple("ABCDEF")
    assert len(days) == 2417 and list(days) == sorted(set(days))
    assert set(MODES) <= returns.keys()
    r = np.column_stack([returns[m] for m in MODES])
    assert r.shape == (len(days), 64) and np.isfinite(r).all() and r.min() > -1
    for period, start in PERIODS:
        rows = list(_contrasts(case, period, r[start:]))
        assert len(rows) == 21
        tables["factors"].extend(rows)
    tables["factor_split"].append(_split(case, r, days))
