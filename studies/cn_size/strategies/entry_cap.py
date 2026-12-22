"""Restrict only the size of new orders, leaving the original Turtle triggers intact."""

from dataclasses import replace
from math import floor

from vnpy_research.strategies import Turtle


class EntryCap(Turtle):
    def __init__(self, cfg, cap_percent):
        super().__init__(cfg)
        self.cap = cap_percent / 100

    def signal(self, c, event, atr):
        original = super().signal(c, event, atr)
        if original is None or original.side != "BUY":
            return original
        assert c.lot == 100
        limit_shares = c.equity * self.cap / original.price
        requested = min(original.requested, floor(limit_shares / c.lot) * c.lot)
        # The broker uses risk / rebased stop distance to convert pending
        # orders on ex-dates. Preserve the capped, pre-rounding share limit.
        allowed = min(original.risk, limit_shares * original.stop_distance)
        return replace(original, requested=requested, risk=allowed)
