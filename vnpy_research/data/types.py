from dataclasses import dataclass
from datetime import date, datetime

from ..markets import MarketRules


@dataclass(frozen=True)
class Request:
    symbol: str
    rules: MarketRules
    interval: str
    first: date
    last: date
    labels: dict[datetime, datetime]

    @property
    def daily(self) -> bool:
        return self.interval == "1d"
