"""Ordinary Shanghai and Shenzhen A-share limit orders in the frozen CN sample.

Use the exchange reference price for the session. Listing days without limits,
relistings and other exceptional sessions need a separate eligibility check.
The order-size functions do not track investor-specific daily buying limits.
"""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from math import floor, isfinite
from re import fullmatch

_TICK = Decimal("0.01")
_CHINEXT_REFORM = "2020-08-24"
_MAIN_ST_REFORM = "2026-07-06"


@lru_cache(maxsize=1024)
def _board(symbol: str) -> str:
    if fullmatch(r"688[0-9]{3}\.SSE", symbol):
        return "star"
    if fullmatch(r"30[01][0-9]{3}\.SZSE", symbol):
        return "chinext"
    if fullmatch(r"(?:60[0135][0-9]{3}\.SSE|00[0-3][0-9]{3}\.SZSE)", symbol):
        return "main"
    raise ValueError(f"Unsupported A-share identifier {symbol!r}")


@lru_cache(maxsize=4096)
def _check_day(day: str) -> None:
    if (
        date.fromisoformat(day).isoformat() != day
        or not "2017-01-01" <= day <= "2026-12-16"
    ):
        raise ValueError(f"Date outside the fixed A-share sample {day!r}")


def limit_prices(
    symbol: str, day: str, preclose: float, st: bool = False
) -> tuple[float, float]:
    """Return the lower and upper daily limits in CNY, rounded to one fen."""
    board = _board(symbol)
    _check_day(day)
    if not isfinite(preclose) or preclose <= 0 or st not in (0, 1):
        raise ValueError("Expected positive reference price and binary ST flag")
    if board == "star" or (board == "chinext" and day >= _CHINEXT_REFORM):
        pct = 20
    elif board == "main" and st and day < _MAIN_ST_REFORM:
        pct = 5
    else:
        pct = 10
    ref = Decimal(str(preclose))
    if ref < _TICK or ref.quantize(_TICK, rounding=ROUND_HALF_UP) != ref:
        raise ValueError("A-share reference price must be in whole fen")
    lower = (ref * (100 - pct) / 100).quantize(_TICK, rounding=ROUND_HALF_UP)
    upper = (ref * (100 + pct) / 100).quantize(_TICK, rounding=ROUND_HALF_UP)
    # A limit must move by at least one tick, subject to the price floor.
    return float(max(_TICK, min(lower, ref - _TICK))), float(max(upper, ref + _TICK))


def buy_lots(symbol: str, qty: float) -> int:
    """Round an aggregate target down to the legal number of shares."""
    board = _board(symbol)
    if not isfinite(qty):
        raise ValueError("Nonfinite share target")
    shares = max(0, floor(qty))
    if board == "star":
        return shares if shares >= 200 else 0
    return shares // 100 * 100


def sell_lots(symbol: str, qty: float, held: int) -> int:
    """Leave residual odd shares alone except on requested liquidation."""
    regular = buy_lots(symbol, qty)
    if not isfinite(held) or held < 0 or int(held) != held:
        raise ValueError("Invalid holding")
    return int(held) if qty >= held else regular


def max_qty(symbol: str, day: str | None = None) -> int:
    """Maximum shares per limit order. Omit day for end-of-sample terms."""
    board = _board(symbol)
    if day is not None:
        _check_day(day)
    if board == "star":
        return 100_000
    if board == "chinext" and (day is None or day >= _CHINEXT_REFORM):
        return 300_000
    return 1_000_000


def _check_order(side: str, qty: int) -> None:
    if side not in ("BUY", "SELL") or not isfinite(qty) or qty < 0 or int(qty) != qty:
        raise ValueError("Expected BUY/SELL and a nonnegative whole number of shares")


def split_lots(
    symbol: str, side: str, qty: int, day: str | None = None
) -> tuple[int, ...]:
    """Split a legal total into limit orders. Call sell_lots first for sales."""
    cap = max_qty(symbol, day)
    _check_order(side, qty)
    if side == "BUY" and buy_lots(symbol, qty) != qty:
        raise ValueError("Illegal aggregate buy quantity")
    full, tail = divmod(int(qty), cap)
    if tail == 0:
        return (cap,) * full
    if full and tail < 200 and _board(symbol) == "star":
        # Redistribute to avoid a standalone child order below 200 shares.
        return (cap,) * (full - 1) + (cap + tail - 200, 200)
    # Any residual odd shares are in the final sale only.
    return (cap,) * full + (tail,)


def costs(
    symbol: str,
    day: str,
    side: str,
    qty: int,
    price: float,
    commission: float = 0.0005,
    minimum: float = 5.0,
) -> dict[str, float]:
    """CNY costs per executed order. Commission includes regulatory and handling fees.

    Apply the commission minimum once per child order on its executed value.
    Transfer fees are separate. Slippage belongs to the execution model.
    """
    _board(symbol)
    _check_day(day)
    _check_order(side, qty)
    if not all(isfinite(x) and x >= 0 for x in (price, commission, minimum)):
        raise ValueError("Expected finite nonnegative price and commission terms")
    if qty and not price:
        raise ValueError("Expected positive execution price")
    value = Decimal(str(price)) * int(qty)
    broker = (
        max(value * Decimal(str(commission)), Decimal(str(minimum)))
        if qty
        else Decimal(0)
    )
    stamp = (
        value * Decimal("0.001" if day < "2023-08-28" else "0.0005")
        if side == "SELL"
        else Decimal(0)
    )
    transfer = value * Decimal("0.00002" if day < "2022-04-29" else "0.00001")
    amounts = {
        "commission": broker.quantize(_TICK, rounding=ROUND_HALF_UP),
        "stamp": stamp.quantize(_TICK, rounding=ROUND_HALF_UP),
        "transfer": transfer.quantize(_TICK, rounding=ROUND_HALF_UP),
    }
    amounts["total"] = sum(amounts.values(), Decimal(0))
    return {key: float(amount) for key, amount in amounts.items()}
