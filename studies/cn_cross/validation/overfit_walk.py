"""Expanding historical choices, scored on the next calendar year only.

The series are pre-existing account returns. The gap excludes observations from
ranking, but positions and orders in each account still cross year boundaries.
Concatenated scores ignore switching costs and cannot represent a live account.
"""

from bisect import bisect_left

import numpy as np

from studies.cn_cross.validation.metrics import performance

FIXED = {
    "focus": "30A-26-VH",
    "base": "22N-25-FR",
    "old": "30A-26-FR",
    "simple": "24A-25-FR",
}
EPS = 1e-12


def _stats(series):
    # The opening value belongs in the peak history, including on January 1.
    if len(series) < 2 or series.std(ddof=1) == 0:
        raise ValueError("A sample Sharpe requires two or more nonconstant returns")
    stats = performance(np.r_[1.0, np.cumprod(1 + series)], series)
    return dict(
        sharpe=float(stats["sharpe"]),
        ret=float(stats["total"]),
        annual=float(stats["annual"]),
        drawdown=float(stats["drawdown"]),
    )


def _choose(training):
    stats = {k: _stats(r) for k, r in training.items()}
    eligible = [k for k, x in stats.items() if x["drawdown"] >= -0.30 - EPS]
    if not eligible:
        raise ValueError("No training path satisfies the drawdown constraint")
    peak = max(stats[k]["sharpe"] for k in eligible)
    ties = [k for k in eligible if peak - stats[k]["sharpe"] <= EPS]
    chosen = min(ties)
    return chosen, dict(
        chosen=chosen,
        eligible=len(eligible),
        ties=len(ties),
        **{"pre_" + field: value for field, value in stats[chosen].items()},
    )


def _score(returns, days, start, end, selected):
    """Score every path on a common interval without a future drawdown filter."""
    if len(selected) != end - start:
        raise ValueError("Mismatched scoring interval")
    stats = {k: _stats(r[start:end]) for k, r in returns.items()}
    sharpes = np.array([x["sharpe"] for x in stats.values()])

    def ranked(values):
        # Competition rank. A stitched score can fall below all n fixed paths.
        return dict(**values, rank=1 + int(np.sum(sharpes > values["sharpe"] + EPS)))

    row = dict(
        start=days[start],
        end=days[end - 1],
        days=end - start,
        paths=len(stats),
        median=float(np.median(sharpes)),
        **ranked(_stats(selected)),
    )
    for name, k in FIXED.items():
        for field, value in ranked(stats[k]).items():
            row[name + "_" + field] = value
    return row


def walk(returns, days):
    """Return calendar-year diagnostics and stitched scores as flat CSV records.

    Ranking starts in 2017. At least the entire 2017-2019 history must be
    available, so the 60-session gap starts with the 2021 evaluation. Both
    versions also report matched 2021 and 2022 starts. All end in 2026 YTD.
    """
    days = list(days)
    if days != sorted(set(days)) or {int(d[:4]) for d in days} != set(
        range(2017, 2027)
    ):
        raise ValueError("Expected chronological sessions from 2017 to 2026")
    if not set(FIXED.values()).issubset(returns):
        raise ValueError("Missing fixed comparison path")
    series = {k: np.asarray(r, dtype=float) for k, r in returns.items()}
    for key, r in series.items():
        if r.shape != (len(days),) or not np.isfinite(r).all() or np.any(r <= -1):
            raise ValueError(f"Invalid daily returns for {key}")

    cuts = {y: bisect_left(days, f"{y}-01-01") for y in range(2020, 2028)}
    details, summary = [], []
    for gap in (0, 60):
        by_year = {}
        for year in range(2020, 2027):
            start, end = cuts[year], cuts[year + 1]
            stop = start - gap
            if stop < cuts[2020]:
                continue
            key, choice = _choose({k: r[:stop] for k, r in series.items()})
            score = _score(series, days, start, end, series[key][start:end])
            row = dict(
                gap=gap,
                year=year,
                train_start=days[0],
                train_end=days[stop - 1],
                train_n=stop,
                **choice,
                **score,
            )
            details.append(row)
            by_year[year] = row

        for first in (2020, 2021, 2022):
            if first not in by_year:
                continue
            part = [by_year[y] for y in range(first, 2027)]
            picks = [x["chosen"] for x in part]
            joined = np.concatenate(
                [
                    series[x["chosen"]][cuts[x["year"]] : cuts[x["year"] + 1]]
                    for x in part
                ]
            )
            score = _score(series, days, cuts[first], len(days), joined)

            def wins(a, b, rows=part):
                return sum(x[a] > x[b] + EPS for x in rows)

            summary.append(
                dict(
                    gap=gap,
                    start_year=first,
                    years=len(part),
                    above_median=wins("sharpe", "median"),
                    beat_base=wins("sharpe", "base_sharpe"),
                    beat_focus=wins("sharpe", "focus_sharpe"),
                    focus_selected=picks.count(FIXED["focus"]),
                    focus_above_median=wins("focus_sharpe", "median"),
                    focus_beat_base=wins("focus_sharpe", "base_sharpe"),
                    focus_beat_old=wins("focus_sharpe", "old_sharpe"),
                    focus_beat_simple=wins("focus_sharpe", "simple_sharpe"),
                    switches=sum(
                        a != b for a, b in zip(picks[:-1], picks[1:], strict=True)
                    ),
                    **score,
                )
            )
    return details, summary
