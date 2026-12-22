"""As-of CSI_n8 selector for an already closed A-share week, matching run 050."""

from datetime import date
from itertools import pairwise

import numpy as np

from ..experiments.panel import aligned, identify
from .cap import choose


def _history(symbol, n, bars, reference, status):
    b = np.asarray(bars, dtype=float)
    ref = np.asarray(reference, dtype=float)
    warning = np.asarray(status)
    if b.shape not in ((n, 4), (n, 5)) or ref.shape != (n,):
        raise ValueError(f"{symbol}: bars or preclose do not end at the cutoff")
    if warning.shape not in ((), (n,)):
        raise ValueError(f"{symbol}: ST history does not end at the cutoff")

    px = b[:, :4]
    missing = (px == 0).all(axis=1) | np.isnan(px).all(axis=1)
    ts = np.flatnonzero(~missing)
    valid = px[ts]
    if not np.isfinite(valid).all() or (valid <= 0).any():
        raise ValueError(f"{symbol}: invalid or partially missing OHLC")
    if b.shape[1] == 5:
        volume = b[:, 4]
        if (
            (~np.isfinite(volume[ts])).any()
            or (volume[ts] <= 0).any()
            or not (np.isnan(volume[missing]) | (volume[missing] == 0)).all()
        ):
            raise ValueError(f"{symbol}: volume conflicts with tradability")
    if len(ts) < 100 or missing[-1]:
        return None
    st = warning.item() if warning.ndim == 0 else warning[-1]
    if st not in (0, 1):
        raise ValueError(f"{symbol}: expected 0 or 1 for ST on the cutoff day")
    if st:
        return None
    prev = ref[ts]
    if not np.isfinite(prev[1:]).all() or (prev[1:] <= 0).any():
        raise ValueError(f"{symbol}: missing ex-rights reference price")

    # n is the first *unseen* session. Windows count valid bars, correlations
    # count calendar sessions. Suspensions must not become zero-return bars.
    _, _, scores, actions, _ = identify(ts, valid, [], np.array([n]), prev)
    returns = aligned(n, ts, valid[:, 3], actions)
    return scores[0], returns[-60:]


def weekly_eight(days, effective, members, px, preclose, st, ends=None):
    """Return the eight symbols in frozen selection order.

    Supply the exchange session calendar through the previous week's close
    (ISO dates), the next trading day and its as-known 300-member list. The
    caller verifies calendar completeness and announcement times. Supply the
    same calendar for every member, including history before index admission.
    px[s] contains raw yuan OHLC with optional share volume. All-zero or
    all-NaN prices mean no bar. preclose[s] contains each day's official
    reference in yuan, st[s] the final-day ST flag or its full history, and
    ends[s] the optional exclusive end date. Do not append the effective bar.
    """
    n = len(days)
    calendar = [date.fromisoformat(str(d)) for d in days]
    start = date.fromisoformat(str(effective))
    if n < 100 or any(a >= b for a, b in pairwise(calendar)):
        raise ValueError("Need at least 100 strictly increasing trading dates")
    if (
        start <= calendar[-1]
        or start.isocalendar()[:2] == calendar[-1].isocalendar()[:2]
    ):
        raise ValueError("Effective date must start a later trading week")
    symbols = sorted(members)
    if len(symbols) != 300 or len(set(symbols)) != 300:
        raise ValueError("Need 300 distinct effective CSI300 members")
    ends = {} if ends is None else ends
    eligible, scores, returns = [], [], []
    for s in symbols:
        if s == "689009.SSE" or (ends.get(s) and str(ends[s]) <= str(effective)):
            continue
        if s not in px or s not in preclose or s not in st:
            raise ValueError(f"{s}: missing CSI300 member data")
        row = _history(s, n, px[s], preclose[s], st[s])
        if row is not None:
            eligible.append(s)
            scores.append(row[0])
            returns.append(row[1])

    # Sorting by symbol before stable ranking reproduces the wide-table
    # tie-break in 033. Run 050 established n8 is the prefix of the cap80 ten.
    picks, *_ = choose(scores, returns)
    return [eligible[i] for i in picks[:8]]
