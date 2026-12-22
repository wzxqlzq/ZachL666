"""Restrict the planned cash amount of a fresh buy, without rebalancing."""

from dataclasses import replace
from math import floor


class Capped:
    def __init__(self, strategy, fraction):
        self.strategy = strategy
        self.fraction = fraction

    def on_bar(self, context):
        sig = self.strategy.on_bar(context)
        if sig is None or sig.side != "BUY":
            return sig
        allowed = (
            floor(sig.equity * self.fraction / sig.price / context.lot) * context.lot
        )
        return replace(sig, requested=min(allowed, sig.requested))
