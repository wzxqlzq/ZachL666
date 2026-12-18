"""Exchange events: per OLD share, independent of price and volume fields."""

import csv
from dataclasses import dataclass, replace
from datetime import date
from math import isfinite
from pathlib import Path

from vnpy.trader.object import BarData


@dataclass(frozen=True)
class Action:
    symbol: str
    record: date
    ex: date
    multiplier: float  # prior unit -> ex-day unit, not a cash payment
    cash: float = 0
    bonus: float = 0
    transfer: float = 0
    rights: float = 0
    price: float = 0
    payment: date | None = None
    listing: date | None = None
    subscribe: date | None = None

    def __post_init__(self) -> None:
        values = (
            self.multiplier,
            self.cash,
            self.bonus,
            self.transfer,
            self.rights,
            self.price,
        )
        if (
            not all(isfinite(v) and v >= 0 for v in values)
            or not self.multiplier
            or self.record >= self.ex
            or not (self.cash or self.bonus or self.transfer or self.rights)
            or self.cash
            and (not self.payment or self.payment < self.ex)
            or (self.rights or self.bonus or self.transfer)
            and (not self.listing or self.listing < self.ex)
            or self.rights
            and (
                not self.price
                or not self.subscribe
                or not self.record < self.subscribe <= self.ex
            )
        ):
            raise ValueError(f"Invalid corporate action: {self}")

    def rebase(self, bar: BarData) -> BarData:
        if bar.datetime.date() >= self.ex:
            return bar
        # Keep sub-cent precision without turning an exact channel touch into a breakout.
        return replace(
            bar,
            open_price=round(bar.open_price * self.multiplier, 10),
            high_price=round(bar.high_price * self.multiplier, 10),
            low_price=round(bar.low_price * self.multiplier, 10),
            close_price=round(bar.close_price * self.multiplier, 10),
        )


Events = dict[date, list[Action]]


def load_actions(
    root: Path,
    symbols: set[str],
    start: date,
    end: date,
    filename: str = "cn_actions.csv",
) -> Events:
    events: Events = {}
    seen = set()
    with (root / filename).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            s = row["symbol"]
            ex = date.fromisoformat(row["ex"])
            if s not in symbols or ex < start:
                continue
            if (s, ex) in seen:
                raise ValueError(f"Duplicate action: {s} {ex}")
            seen.add((s, ex))
            event = Action(
                s,
                date.fromisoformat(row["record"]),
                ex,
                float(row["multiplier"]),
                cash=float(row["cash"]),
                bonus=float(row["bonus"]),
                transfer=float(row["transfer"]),
                rights=float(row["rights"]),
                price=float(row["price"]),
                payment=date.fromisoformat(row["payment"]) if row["payment"] else None,
                listing=date.fromisoformat(row["listing"]) if row["listing"] else None,
                subscribe=date.fromisoformat(row["subscribe"])
                if row["subscribe"]
                else None,
            )
            if ex <= end or (event.subscribe and event.subscribe <= end):
                events.setdefault(ex, []).append(event)
    return events
