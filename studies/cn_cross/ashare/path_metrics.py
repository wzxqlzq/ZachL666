"""Day-end drawdowns, losses and complete-month windows on paired CN accounts."""

from collections import defaultdict
from datetime import date
from functools import lru_cache
from math import fsum, sqrt

import numpy as np

from .exit_check import FULL, reconstruct


@lru_cache(maxsize=4)
def _spans(days):
    """Assume a complete starting month and exclude the final partial month."""
    if not days or any(a >= b for a, b in zip(days[:-1], days[1:], strict=True)):
        raise ValueError("expected unique increasing trading dates")
    starts = []
    previous = None
    for i, label in enumerate(days):
        stamp = date.fromisoformat(label)
        month = 12 * stamp.year + stamp.month
        if month != previous:
            if previous is not None and month != previous + 1:
                raise ValueError("missing calendar month")
            starts.append(i)
            previous = month
    # Trading day i is the change from nav[i] to nav[i+1].
    return tuple(zip(starts[:-36], starts[36:], strict=True))


def _dd(nav):
    return 1 - nav / np.maximum.accumulate(nav)


def _annual(nav):
    return float((nav[-1] / nav[0]) ** (252 / (len(nav) - 1)) - 1)


def _windows(nav, returns, days):
    """Summarize 36-month windows stepped one month at a time, as in 055."""
    spans = _spans(days)
    out = dict(
        roll_n=len(spans),
        annual36=None,
        mdd36=None,
        calmar36=None,
        roll_p10=None,
        roll_median=None,
        roll_min=None,
        roll_positive=None,
        roll_worst_dd=None,
    )
    if not spans:
        return out
    sharpes = []
    worst = positive = 0
    for a, stop in spans:
        path = nav[a : stop + 1]
        r = returns[a:stop]
        vol = r.std(ddof=1)
        if vol > 0:
            sharpes.append(sqrt(252) * r.mean() / vol)
        mdd = float(_dd(path).max())
        worst = max(worst, mdd)
        positive += int(path[-1] > path[0])
    annual = _annual(path)
    out.update(
        annual36=annual,
        mdd36=mdd,
        calmar36=annual / mdd if mdd else None,
        roll_positive=positive / len(spans),
        roll_worst_dd=worst,
    )
    # Never drop zero-volatility windows selectively when reporting percentiles.
    if len(sharpes) == len(spans):
        out.update(
            roll_p10=float(np.quantile(sharpes, 0.10)),
            roll_median=float(np.median(sharpes)),
            roll_min=float(min(sharpes)),
        )
    return out


def summarize(nav, days):
    """Input includes starting equity, but dates and the Ulcer RMS exclude it.

    Returns and loss magnitudes are fractions. Tail losses use the worst
    ceil(n/20) days, with the boundary observation defining empirical VaR.
    Durations count trading sessions. An unfinished drawdown has no recovery
    date or recovery interval but contributes to time spent underwater.
    """
    nav = np.asarray(nav, dtype=float)
    days = tuple(days)
    if (
        nav.shape != (len(days) + 1,)
        or not days
        or not np.isfinite(nav).all()
        or np.any(nav <= 0)
    ):
        raise ValueError("expected initial equity and one positive NAV per session")
    returns = np.diff(nav) / nav[:-1]
    n = (len(days) + 19) // 20
    losses = np.maximum(-np.sort(returns)[:n], 0)
    dd = _dd(nav)
    trough = int(dd.argmax())
    mdd = float(dd[trough])
    highs = np.flatnonzero(dd == 0)
    pos = int(np.searchsorted(highs, trough, side="right"))
    peak = int(highs[pos - 1])
    back = int(highs[pos]) if pos < len(highs) else None
    longest = int(np.diff(highs, append=len(nav)).max() - 1)
    labels = ("initial", *days)
    return dict(
        ulcer=float(np.sqrt(np.mean(dd[1:] ** 2))),
        mdd=mdd,
        mar=_annual(nav) / mdd if mdd else None,
        tail_n=n,
        var95=float(losses[-1]),
        cvar95=float(losses.mean()),
        worst_loss=float(losses[0]),
        peak_day=labels[peak] if mdd else "",
        trough_day=labels[trough] if mdd else "",
        recovered_day=labels[back] if mdd and back is not None else "",
        peak_to_back=back - peak if mdd and back is not None else None,
        trough_to_back=back - trough if mdd and back is not None else None,
        underwater_max=longest,
        underwater_share=float(np.mean(dd[1:] > 0)),
        **_windows(nav, returns, days),
    )


def exit_summary(b):
    """Net change from signal close to execution, one observation per full exit.

    Use the independent signal reconstruction and its corporate-action effects.
    Exclude cap and budget trims. A pending or cancelled exit does not provide
    a completed observation, even if some shares sold before the cutoff.
    """
    events, pending = reconstruct(b)
    groups = defaultdict(list)
    for e in events:
        if e["reason"] in FULL:
            groups[e["symbol"], e["signal"], e["reason"]].append(e)
    pending = {key for key in pending if key[2] in FULL}
    gaps, effects = [], []
    delayed = 0
    for key, rows in groups.items():
        if key in pending or rows[-1]["status"] != "filled":
            continue
        filled = [e for e in rows if e["qty"]]
        basis = fsum(e["basis"] for e in filled)
        gaps.append(fsum(e["net_cny"] for e in filled) / basis)
        effects.append(fsum(e["nav_effect"] for e in filled))
        delayed += int(filled[-1]["sessions"] > 1)
    tail = sorted(gaps)[: (len(gaps) + 19) // 20]
    return dict(
        exit_signals=len(groups.keys() | pending),
        exit_filled=len(gaps),
        exit_pending=len(pending),
        exit_delayed=delayed,
        exit_gap_mean=fsum(gaps) / len(gaps) if gaps else None,
        exit_gap_p05=float(np.quantile(gaps, 0.05)) if gaps else None,
        exit_gap_min=min(gaps, default=None),
        exit_nav_min=min(effects, default=None),
        exit_tail_mean=fsum(tail) / len(tail) if tail else None,
    )
