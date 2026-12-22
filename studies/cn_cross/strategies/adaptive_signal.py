"""Point-in-time closing signals for a next-open position limit."""

import numpy as np


class Signals:
    """Cache the same stock and as-of date across replays on one frozen input."""

    def __init__(self, v):
        self.v = v
        self._cache = {}

    def __call__(self, s, i):
        key = s, i
        if key not in self._cache:
            self._cache[key] = self._compute(s, i)
        return self._cache[key]

    def _compute(self, s, i):
        raw = self.v.px[s]
        if not 0 <= i < len(raw):
            raise IndexError(i)
        # Include today's bar only when it traded. On suspended dates, past
        # bars still need any intervening changes of price unit through i.
        days = np.flatnonzero(raw[: i + 1, 4])[-21:]
        if len(days) != 21:
            raise ValueError(f"{s} needs 21 traded bars through session {i}")
        prices = raw[days, 1:4].astype(float, copy=True)
        for j, event in sorted(self.v.events.get(s, {}).items()):
            if days[0] < j <= i:
                factor = float(event["multiplier"])
                for q in np.flatnonzero(days < j):
                    prices[q] = [round(float(x) * factor, 10) for x in prices[q]]

        high, low, close = prices.T
        if not np.isfinite(prices).all() or np.min(close) <= 0:
            raise ValueError(f"Invalid quote for {s} through session {i}")
        tr = np.maximum(high[1:], close[:-1]) - np.minimum(low[1:], close[:-1])
        atr_pct = sum(map(float, tr)) / 20 / float(close[-1])
        path = sum(map(float, np.abs(np.diff(close))))
        efficiency = float(close[-1] - close[0]) / path if path else 0.0
        return atr_pct, efficiency


def ceiling(center, mode, atr_pct, efficiency):
    """Return a fraction of account equity, with no intermediate rounding."""
    v = max(-1.0, min(1.0, (0.025 - atr_pct) / 0.015))
    t = max(-1.0, min(1.0, (efficiency - 0.20) / 0.30))
    if mode == "F":
        limit = center
    elif mode == "V":
        limit = center + 0.03 * v
    elif mode == "T":
        limit = center + 0.03 * t
    elif mode == "B":
        limit = center + 0.03 * (v + t)
    elif mode == "W":
        limit = center + 0.06 * max(0.0, min(v, t))
    else:
        raise ValueError(f"Unknown ceiling mode {mode!r}")
    return max(0.20, min(0.32, limit))
