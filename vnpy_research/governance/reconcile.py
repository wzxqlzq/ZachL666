"""Pure price-basis reconciliation. No network or filesystem access."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from math import prod
from ..data.providers import Quote
from ..markets import Slot

# Multipliers of the existing split-adjusted research unit, verified against
# raw prices on both sides of the documented ex-dates. Not cash events.
ACTIONS = {
    "600030.SSE": [
        (
            date(2022, 1, 27),
            0.942801169,
            "rights",
            "https://www.citics.com/newsite/tzzgx/ggyth/gg/aggg/202201/P020220328648174712581.pdf",
        )
    ],
    "00700.SEHK": [
        (
            date(2022, 1, 20),
            0.921856449 / 0.949778557,
            "JD distribution",
            "https://www1.hkexnews.hk/listedco/listconews/sehk/2022/0314/2022031401189.pdf",
        ),
        (
            date(2023, 1, 5),
            0.949778557,
            "Meituan distribution",
            "https://www1.hkexnews.hk/listedco/listconews/sehk/2023/0406/2023040601848.pdf",
        ),
    ],
}


def factor(symbol: str, day: date, splits: dict[date, float]) -> float:
    return prod(mult for ex, mult, _, _ in ACTIONS.get(symbol, []) if day < ex) / prod(
        r for ex, r in splits.items() if day < ex
    )


def price_check(old: Quote, other: Quote) -> str:
    """Half cent absolute tolerance for two-decimal feeds, not a rounding step."""
    if abs(old.close - other.close) > 0.0051:
        return "close_conflict"
    if (
        max(
            abs(old.open - other.open),
            abs(old.high - other.high),
            abs(old.low - other.low),
        )
        > 0.0051
    ):
        return "range_conflict"
    if other.volume and abs(old.volume / other.volume - 1) > 0.01:
        return "volume_conflict"
    return "matched"


def corroborated(
    raw: list[float], check: list[float] | None, index: bool = False
) -> bool:
    """Compare unadjusted OHLC first; do not treat partial sessions as full days."""
    return bool(
        check
        and len(check) == 5
        and all(abs(x - y) <= 0.0051 for x, y in zip(raw[:4], check[:4], strict=True))
        and (index or (check[4] > 0 and abs(raw[4] / check[4] - 1) <= 0.01))
    )


def daily(
    symbol: str,
    stamp: datetime,
    old: Quote | None,
    raw: list[float] | None,
    splits: dict[date, float],
    check: list[float] | None = None,
) -> Quote | None:
    d = stamp.date()
    if symbol == "SP500":
        if not old or not raw:
            return old
        (close,) = raw
        if abs(old.close - close) <= 0.0051:
            return replace(old, quality="matched")
        if not old.low <= close <= old.high:
            return replace(old, quality="close_conflict")
        return replace(old, close=close, source="Yahoo+FRED", quality="official_close")
    if symbol == "CSI300" and raw:
        op, hi, lo, cl, vol = raw
        official = Quote(stamp, op, hi, lo, cl, vol, source="CSI", quality="official")
        if not official.valid():
            raise ValueError(f"Invalid CSI prices: {d}")
        return official
    if symbol == "HSI":
        if not old or not raw:
            return old
        op, hi, lo, cl, _ = raw
        other = Quote(stamp, op, hi, lo, cl, old.volume)
        status = price_check(old, other)
        if (
            status != "matched"
            and other.valid()
            and corroborated(raw, check, index=True)
        ):
            return replace(
                other, source="Sina+Tencent+legacy(volume)", quality="confirmed_index"
            )
        return replace(old, quality=status)
    scale = factor(symbol, d, splits)
    if old:
        if not old.valid() or old.split == 1:
            raise ValueError(f"Invalid price or unknown split: {symbol} {d}")
        # Yahoo's Tencent cash series is nominal HKD, unlike its price series.
        cash = old.dividend
        if symbol == "00700.SEHK" and (
            old.source == "legacy" or old.source.endswith(".finance.yahoo.com")
        ):
            cash *= factor(symbol, d, {})
        old = replace(old, dividend=cash, factor=scale)
    if not raw:
        if old and not old.volume:
            return replace(old, quality="no_trade")
        return old
    op, hi, lo, cl, volume = raw
    candidate = Quote(
        stamp,
        op * scale,
        hi * scale,
        lo * scale,
        cl * scale,
        volume / scale,
        old.dividend if old else 0,
        old.split if old else 0,
        source="Sina+Tencent",
        factor=scale,
    )
    if not candidate.valid() or volume <= 0:
        return replace(old, quality="reference_invalid") if old else None
    # NYSE opening auctions failed and trades were subsequently busted.
    # https://www.sec.gov/files/litigation/admin/2026/34-104934.pdf
    if symbol.endswith(".NYSE") and d == date(2023, 1, 24):
        if not old or not old.volume:
            return None
        if price_check(old, candidate) != "matched":
            return replace(old, quality="auction_conflict")
    if not old or not old.volume:
        if not corroborated(raw, check):
            return replace(old, quality="reference_conflict") if old else None
        return replace(candidate, quality="replaced_zero" if old else "filled_daily")
    status = price_check(old, candidate)
    # Two vendors may share an incomplete feed. A materially smaller session
    # volume is a veto even if their OHLC match perfectly.
    if (
        status in ("close_conflict", "range_conflict")
        and corroborated(raw, check)
        and candidate.volume >= old.volume * 0.99
    ):
        # Even a rounding change in an uncontested price may cross a strict breakout.
        def keep(a: float, b: float) -> float:
            return a if abs(a - b) <= 0.0051 else b

        corrected = replace(
            candidate,
            open=keep(old.open, candidate.open),
            high=keep(old.high, candidate.high),
            low=keep(old.low, candidate.low),
            close=keep(old.close, candidate.close),
            quality="confirmed_" + status.split("_")[0],
        )
        return (
            corrected
            if corrected.valid()
            else replace(candidate, quality=corrected.quality)
        )
    return replace(old, quality=status)


def observation(stamp: datetime, values: list | None) -> Quote | None:
    if not values or any(x is None for x in values):
        return None
    op, hi, lo, cl, vol = values
    bar = Quote(stamp, op, hi, lo, cl, vol, source="Yahoo")
    return bar if bar.valid() and bar.volume > 0 else None


def aggregate(slot: Slot, points: dict[str, list]) -> Quote | None:
    """Accept only a complete set of observed 30m sub-bars for this exact slot."""
    start = slot.start
    bars = []
    while start < slot.end:
        bar = observation(start, points.get(start.isoformat()))
        if bar is None:
            return None
        bars.append(bar)
        start += timedelta(minutes=30)
    if start != slot.end or not bars:
        return None
    return Quote(
        slot.start,
        bars[0].open,
        max(q.high for q in bars),
        min(q.low for q in bars),
        bars[-1].close,
        sum(q.volume for q in bars),
        source="Yahoo:30m",
        quality="filled_30m",
    )


def recover(
    slot: Slot,
    points: dict[str, list],
    half_hours: dict[str, list],
    day: Quote | None,
    half_day: bool,
    prior_volume: float,
) -> Quote | None:
    """Do not infer an opening price or a trade from the daily candle."""
    if not day or not day.volume:
        return None
    bar = aggregate(slot, half_hours)
    if not bar:
        bar = observation(slot.start, points.get(slot.source_start.isoformat()))
        if bar:
            bar = replace(bar, quality="filled_hour")
    if not bar and half_day and slot.start.hour == 11 and slot.start.minute == 30:
        # A misplaced Yahoo HK half-day tail. Require the day volume and close
        # to reconcile; an arbitrary closing snapshot cannot create a fill.
        tail = observation(
            slot.start, points.get((slot.end + timedelta(minutes=6)).isoformat())
        )
        if (
            tail
            and abs(tail.close - day.close) < 0.0051
            and abs(prior_volume + tail.volume - day.volume) <= day.volume * 0.001
        ):
            bar = replace(tail, quality="relabeled_tail", source="Yahoo:12:06+Sina")
    if bar and bar.high <= day.high + 0.0051 and bar.low >= day.low - 0.0051:
        return bar
    return None
