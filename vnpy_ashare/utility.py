"""Symbol, time and data conversion helpers."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData


CHINA_TZ = ZoneInfo("Asia/Shanghai")

LEGACY_TO_EXCHANGE: dict[str, Exchange] = {
    "SH": Exchange.SSE,
    "SSE": Exchange.SSE,
    "SZ": Exchange.SZSE,
    "SZSE": Exchange.SZSE,
    "BJ": Exchange.BSE,
    "BSE": Exchange.BSE,
}

EXCHANGE_TO_LEGACY: dict[Exchange, str] = {
    Exchange.SSE: "SH",
    Exchange.SZSE: "SZ",
    Exchange.BSE: "BJ",
}


def split_symbol(value: str, exchange: Exchange | None = None) -> tuple[str, Exchange]:
    """Parse either legacy ``000001.SZ`` or vn.py ``000001.SZSE`` symbols."""

    text = value.strip().upper()
    if "." in text:
        symbol, suffix = text.rsplit(".", 1)
        resolved = LEGACY_TO_EXCHANGE.get(suffix)
        if resolved is None:
            raise ValueError(f"Unsupported A-share exchange suffix: {suffix}")
        return symbol, resolved
    if exchange is not None:
        return text, exchange
    if text.startswith(("43", "83", "87", "88", "92")):
        return text, Exchange.BSE
    if text.startswith(("5", "6", "90")):
        return text, Exchange.SSE
    return text, Exchange.SZSE


def to_vt_symbol(value: str, exchange: Exchange | None = None) -> str:
    symbol, resolved = split_symbol(value, exchange)
    return f"{symbol}.{resolved.value}"


def to_legacy_symbol(value: str, exchange: Exchange | None = None) -> str:
    symbol, resolved = split_symbol(value, exchange)
    suffix = EXCHANGE_TO_LEGACY.get(resolved)
    if not suffix:
        raise ValueError(f"Unsupported A-share exchange: {resolved.value}")
    return f"{symbol}.{suffix}"


def normalize_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=CHINA_TZ)
    return value.astimezone(CHINA_TZ)


def daily_bar(
    *,
    symbol: str,
    exchange: Exchange,
    trade_date: date,
    open_price: float,
    high_price: float,
    low_price: float,
    close_price: float,
    volume: float,
    turnover: float = 0,
    gateway_name: str,
) -> BarData:
    return BarData(
        symbol=symbol,
        exchange=exchange,
        datetime=datetime.combine(trade_date, time.min, CHINA_TZ),
        interval=Interval.DAILY,
        volume=volume,
        turnover=turnover,
        open_price=open_price,
        high_price=high_price,
        low_price=low_price,
        close_price=close_price,
        gateway_name=gateway_name,
    )


def parse_sessions(
    values: list[str] | tuple[str, ...],
) -> tuple[tuple[time, time], ...]:
    sessions: list[tuple[time, time]] = []
    for value in values:
        start_text, end_text = value.split("-", 1)
        sessions.append((time.fromisoformat(start_text), time.fromisoformat(end_text)))
    return tuple(sessions)


def in_sessions(now: datetime, sessions: tuple[tuple[time, time], ...]) -> bool:
    current = now.astimezone(CHINA_TZ).time().replace(tzinfo=None)
    return any(start <= current <= end for start, end in sessions)


def latest_scheduled_date(now: datetime, weekday: int, scheduled_time: time) -> date:
    """Return the most recent configured schedule date not later than ``now``."""

    local = now.astimezone(CHINA_TZ)
    days_back = (local.weekday() - weekday) % 7
    scheduled_date = local.date() - timedelta(days=days_back)
    scheduled_dt = datetime.combine(scheduled_date, scheduled_time, CHINA_TZ)
    if scheduled_dt > local:
        scheduled_date -= timedelta(days=7)
    return scheduled_date
