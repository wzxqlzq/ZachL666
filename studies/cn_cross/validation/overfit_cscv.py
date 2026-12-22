"""Rank reversal in fixed strategy families using complementary half-samples.

One row per directed split. Splits overlap and cannot be counted as independent
trials. A fixed strategy chosen after seeing the full sample is descriptive.
"""

from datetime import date
from itertools import combinations
from math import comb, fsum

import numpy as np


def _scores(matrix, blocks, subsets):
    """Pool the daily observations, weighting each trading day equally."""
    counts = np.array([len(b) for b in blocks])
    means = np.stack([matrix[b].mean(axis=0) for b in blocks])
    ss = np.stack(
        [
            np.sum((matrix[b] - m) ** 2, axis=0)
            for b, m in zip(blocks, means, strict=True)
        ]
    )
    scores = []
    for selection in subsets:
        idx = list(selection)
        n = counts[idx].sum()
        mu = np.average(means[idx], axis=0, weights=counts[idx])
        total = (ss[idx] + counts[idx, None] * (means[idx] - mu) ** 2).sum(axis=0)
        if n < 2 or np.any(total <= 0):
            raise ValueError("Cannot rank a half-sample with undefined Sharpe")
        scores.append(np.sqrt(252.0) * mu / np.sqrt(total / (n - 1)))
    return scores


def _split(train, test, keys, focus):
    """Average over tied training winners, scoring each winner before averaging."""
    # Ignore differences below reporting precision from floating-point pooling.
    train_order = np.round(train, 12)
    test_order = np.round(test, 12)
    winners = np.flatnonzero(train_order == train_order.max())
    ordered = np.sort(test_order)
    lo = np.searchsorted(ordered, test_order, side="left")
    hi = np.searchsorted(ordered, test_order, side="right")
    ascending = (lo + hi + 1) / 2
    descending = len(keys) + 1 - ascending
    # Divide the ascending midrank by N+1 so neither tail has infinite odds.
    logits = np.log(ascending / descending)
    chosen = logits[winners]
    return dict(
        winners="|".join(keys[j] for j in winners),
        ties=len(winners),
        train_sharpe=float(train[winners].mean()),
        test_sharpe=float(test[winners].mean()),
        test_rank=float(descending[winners].mean()),
        logit=float(chosen.mean()),
        below=float(np.mean(chosen <= 0)),
        strict=float(np.mean(chosen < 0)),
        negative=float(np.mean(test[winners] < 0)),
        test_median=float(np.median(test)),
        focus_sharpe=float(test[focus]),
        focus_rank=float(descending[focus]),
        focus_below=int(logits[focus] <= 0),
        focus_weight=float(np.mean(winners == focus)),
    )


def _scheme(matrix, blocks, labels, name, keys, focus):
    k = len(blocks)
    choices = list(combinations(range(k), k // 2))
    scores = dict(zip(choices, _scores(matrix, blocks, choices), strict=True))
    rows = []
    for i, train in enumerate(choices, 1):
        test = tuple(j for j in range(k) if j not in train)
        n = sum(len(blocks[j]) for j in train)
        rows.append(
            dict(
                scheme=name,
                blocks=k,
                split=i,
                train_blocks="|".join(labels[j] for j in train),
                test_blocks="|".join(labels[j] for j in test),
                train_days=n,
                test_days=len(matrix) - n,
                **_split(scores[train], scores[test], keys, focus),
            )
        )
    assert len(rows) == comb(k, k // 2)

    def avg(field):
        return fsum(row[field] for row in rows) / len(rows)

    summary = dict(
        scheme=name,
        blocks=k,
        paths=len(keys),
        splits=len(rows),
        ties=sum(row["ties"] > 1 for row in rows),
        pbo=avg("below"),
        below_count=fsum(row["below"] for row in rows),
        pbo_strict=avg("strict"),
        mean_train=avg("train_sharpe"),
        mean_test=avg("test_sharpe"),
        mean_decay=avg("train_sharpe") - avg("test_sharpe"),
        mean_rank=avg("test_rank"),
        mean_excess=avg("test_sharpe") - avg("test_median"),
        negative_rate=avg("negative"),
        focus_mean=avg("focus_sharpe"),
        focus_rank=avg("focus_rank"),
        focus_below=avg("focus_below"),
        focus_wins=fsum(row["focus_weight"] for row in rows),
    )
    return rows, summary


def diagnose(returns, days, focus="30A-26-VH"):
    """Score previously deduplicated return paths without slicing a new portfolio.

    The caller freezes the full-period drawdown-eligible family. Ranking within
    disjoint sets of dates only uses annualized sample Sharpe, with zero cash rate.
    """
    keys = sorted(returns)
    if focus not in returns or len(keys) < 2:
        raise ValueError("Include the fixed strategy and at least one comparator")
    dates = [date.fromisoformat(str(day)) for day in days]
    if len(dates) < 12 or dates != sorted(set(dates)):
        raise ValueError("Expected sorted, unique trading dates")
    years = np.array([d.year for d in dates])
    if set(years) != set(range(2017, 2027)):
        raise ValueError("Expected all ten calendar years from 2017 through 2026")
    matrix = np.column_stack([np.asarray(returns[k], dtype=float) for k in keys])
    if matrix.shape != (len(dates), len(keys)) or not np.isfinite(matrix).all():
        raise ValueError("Return paths must be finite and match the calendar")
    detail, summary = [], []
    for k in (10, 8, 12):
        if k == 10:
            blocks = [np.flatnonzero(years == y) for y in range(2017, 2027)]
            labels = [str(y) for y in range(2017, 2027)]
            name = "years"
        else:
            blocks = np.array_split(np.arange(len(dates)), k)
            labels = [str(j + 1) for j in range(k)]
            name = f"equal{k}"
        rows, aggregate = _scheme(matrix, blocks, labels, name, keys, keys.index(focus))
        detail.extend(rows)
        summary.append(aggregate)
    return detail, summary
