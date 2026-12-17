"""Stable ordering also determines priority when several entries compete for cash."""

from collections.abc import Iterable
from datetime import date


class FixedPool:
    def __init__(self, symbols: Iterable[str]) -> None:
        self.symbols = tuple(sorted(symbols))

    def select(self, as_of: date) -> tuple[str, ...]:
        return self.symbols
