"""Local trading sessions. BarData.datetime is the actual local start of an interval."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

from vnpy.trader.constant import Exchange


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime
    # Yahoo labels by elapsed hours since the opening, including lunchtime.
    source_start: datetime


@dataclass(frozen=True)
class MarketRules:
    code: str
    currency: str
    calendar: str
    tz: ZoneInfo
    exchanges: tuple[Exchange, ...]
    default_lot: int
    t_plus_one: bool = False

    def sessions(self, start: date, end: date) -> dict[date, list[Slot]]:
        cal = xcals.get_calendar(
            self.calendar, start=start.isoformat(), end=end.isoformat()
        )
        result: dict[date, list[Slot]] = {}
        for day, row in cal.schedule.iterrows():
            opening = row.open.to_pydatetime().astimezone(self.tz)
            closing = row.close.to_pydatetime().astimezone(self.tz)
            periods = [(opening, closing)]
            if row.notna()["break_start"]:
                periods = [
                    (opening, row.break_start.to_pydatetime().astimezone(self.tz)),
                    (row.break_end.to_pydatetime().astimezone(self.tz), closing),
                ]
            slots = []
            anchor = opening
            for begin, finish in periods:
                if self.code == "CN":
                    anchor = begin  # Sina starts a new hour at the afternoon open.
                while anchor < finish:
                    boundary = anchor + timedelta(hours=1)
                    if boundary > begin:
                        slots.append(
                            Slot(max(begin, anchor), min(boundary, finish), anchor)
                        )
                    anchor = boundary
            result[day.date()] = slots
        return result


MARKETS = {
    "CN": MarketRules(
        "CN",
        "CNY",
        "XSHG",
        ZoneInfo("Asia/Shanghai"),
        (Exchange.SSE, Exchange.SZSE),
        100,
        True,
    ),
    "HK": MarketRules(
        "HK", "HKD", "XHKG", ZoneInfo("Asia/Hong_Kong"), (Exchange.SEHK,), 0
    ),
    "US": MarketRules(
        "US",
        "USD",
        "XNYS",
        ZoneInfo("America/New_York"),
        (Exchange.NASDAQ, Exchange.NYSE, Exchange.BATS),
        1,
    ),
}
