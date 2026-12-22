"""Optional morning execution sensitivity for a single Shanghai or Shenzhen A share.

Input is a pinned, unadjusted, start-labelled CSV for one morning, in Asia/Shanghai.
Columns: symbol,day,start,minutes,open,volume. Volume is shares in this interval.
Mark first_includes_auction if the first volume may include the opening auction.
A no-trade interval has volume 0 and blank open.
The caller supplies the session calendar, official price limits, a pre-funded
order and, for sales, the T+1 sellable balance. Costs are booked separately.

Each attempt uses the prior completed interval for sizing. The next interval's
first print is a proxy price. Its observed volume can only reduce fills ex post.
Fills are available to the account at interval end. No queue depth is inferred.
"""

import csv
import hashlib
import io
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from re import fullmatch

from studies.cn_cross.ashare.rules import buy_lots, max_qty, sell_lots, split_lots


@dataclass(frozen=True)
class Bar:
    start: str
    open: float | None
    volume: int


@dataclass(frozen=True)
class Session:
    symbol: str
    day: str
    minutes: int
    lower: float
    upper: float
    sha256: str
    first_includes_auction: bool
    bars: tuple[Bar, ...]


@dataclass(frozen=True)
class Attempt:
    start: str
    end: str
    planned: int
    submitted: tuple[int, ...]
    filled: int
    price: float | None
    status: str

    @property
    def child_fills(self) -> tuple[int, ...]:
        """Allocate fills in submission order for per-child commission accounting."""
        left = self.filled
        children = []
        for order in self.submitted:
            done = min(order, left)
            children.append(done)
            left -= done
        return tuple(children)


@dataclass(frozen=True)
class Result:
    attempts: tuple[Attempt, ...]
    remaining: int

    @property
    def fills(self) -> tuple[Attempt, ...]:
        return tuple(x for x in self.attempts if x.filled)


def _clock(offset: int) -> str:
    h, m = divmod(9 * 60 + 30 + offset, 60)
    return f"{h:02}:{m:02}"


def _price(value: str | float) -> float:
    try:
        x = Decimal(str(value))
        if not x.is_finite() or x <= 0 or x != x.quantize(Decimal("0.01")):
            raise ValueError("Expected a positive A-share price in whole cents")
    except InvalidOperation as exc:
        raise ValueError("Invalid A-share price") from exc
    return float(x)


def load_session(
    path: Path,
    *,
    sha256: str,
    symbol: str,
    day: str,
    minutes: int,
    lower: float,
    upper: float,
    first_includes_auction: bool = False,
) -> Session:
    """Read a consecutive morning prefix from 09:30, ending no later than 11:30."""
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("Intraday SHA-256 mismatch")
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig")), strict=True)
    header = ["symbol", "day", "start", "minutes", "open", "volume"]
    if next(rows, None) != header:
        raise ValueError("Expected symbol,day,start,minutes,open,volume")
    return from_rows(
        (dict(zip(header, r, strict=True)) for r in rows),
        sha256=sha256,
        symbol=symbol,
        day=day,
        minutes=minutes,
        lower=lower,
        upper=upper,
        first_includes_auction=first_includes_auction,
    )


def from_rows(
    rows: Iterable[Mapping[str, object]],
    *,
    sha256: str,
    symbol: str,
    day: str,
    minutes: int,
    lower: float,
    upper: float,
    first_includes_auction: bool = False,
) -> Session:
    """Use a caller-verified immutable source, identified by its raw file digest.

    Each row requires start ('HH:MM'), open and volume. Optional symbol, day and
    minutes columns must match. A combined first bar can size the next order but
    its volume then supplies an upper bound, not continuous-only liquidity.
    """
    if (
        not fullmatch("[0-9a-f]{64}", sha256)
        or type(first_includes_auction) is not bool
    ):
        raise ValueError("Invalid intraday provenance")
    max_qty(symbol, day)  # Validate against this study's supported A-share universe.
    when = date.fromisoformat(day)
    if when.isoformat() != day or when.weekday() >= 5:
        raise ValueError("Invalid weekday")
    lo, hi = _price(lower), _price(upper)
    if lo >= hi or type(minutes) is not int or minutes not in (1, 5):
        raise ValueError("Invalid price limits or interval")
    bars = []
    for row in rows:
        if not {"start", "open", "volume"}.issubset(row):
            raise ValueError("Expected start, open and volume")
        ticker, d = row.get("symbol", symbol), row.get("day", day)
        width = str(row.get("minutes", minutes))
        start, shares = str(row["start"]), str(row["volume"])
        opening = row["open"]
        offset = len(bars) * minutes
        if (ticker, d, width) != (symbol, day, str(minutes)):
            raise ValueError("Mixed symbol, date or interval")
        if offset >= 120 or start != _clock(offset):
            raise ValueError(f"Missing or unexpected interval at {start}")
        if not shares.isascii() or not shares.isdigit():
            raise ValueError("Expected nonnegative integer share volume")
        volume = int(shares)
        px = _price(str(opening)) if opening not in ("", None) else None
        if (px is None) != (volume == 0) or (px is not None and not lo <= px <= hi):
            raise ValueError("Missing print, inconsistent volume or out-of-band price")
        bars.append(Bar(start, px, volume))
    if not bars:
        raise ValueError("Empty intraday session")
    return Session(
        symbol, day, minutes, lo, hi, sha256, first_includes_auction, tuple(bars)
    )


def match(
    session: Session,
    *,
    side: str,
    qty: int,
    delay: int,
    participation: float,
    slices: int = 1,
    held: int = 0,
    ready_at: int = 0,
) -> Result:
    """Execute a pre-sized order in consecutive intervals. No automatic resubmission.

    delay and ready_at count minutes from 09:30. A signal must be available
    strictly before the first execution interval. Set ready_at=0 for prior-close
    orders. A single participation budget covers all child orders in a bar.
    """
    s, n = session.symbol, session.minutes
    if any(type(v) is not int for v in (qty, held, delay, slices, ready_at)):
        raise ValueError("Shares, delay, ready_at and slices must be integers")
    if side not in ("BUY", "SELL") or qty <= 0 or held < 0:
        raise ValueError("Invalid order")
    if not 0 <= ready_at < delay or delay % n or slices < 1:
        raise ValueError("Invalid order timing")
    if (
        not isinstance(participation, (float, int))
        or isinstance(participation, bool)
        or not 0 < participation <= 1
    ):
        raise ValueError("Participation must be in (0, 1]")
    rate = Decimal(str(participation))
    first = delay // n
    if first + slices > len(session.bars):
        raise ValueError("Requested time not covered by frozen input")
    buy = side == "BUY"

    def legal(shares: int, sold: int = 0) -> int:
        return buy_lots(s, shares) if buy else sell_lots(s, shares, held - sold)

    if legal(qty) != qty or (not buy and qty > held):
        raise ValueError("Order violates lot size or T+1 available balance")

    attempts = []
    filled = planned = 0
    # Use fewer nonempty slices if splitting would create sub-minimum orders.
    minimum = 200 if s.startswith("688") else 100
    active = min(slices, max(1, qty // minimum))
    for j in range(slices):
        i = first + j
        # Round cumulative targets to keep the last slice's odd-share sale legal.
        target = legal(qty * min(j + 1, active) // active)
        part = target - planned
        planned = target
        cap = int(rate * session.bars[i - 1].volume)
        submitted = legal(min(part, cap), filled)
        children = split_lots(s, side, submitted, session.day)
        bar = session.bars[i]
        done = 0
        if not submitted:
            status = "no_lot"
        elif bar.open is None:
            status = "no_volume"
        elif (buy and bar.open == session.upper) or (
            not buy and bar.open == session.lower
        ):
            status = "price_limit"
        else:
            done = legal(min(submitted, int(rate * bar.volume)), filled)
            status = (
                "filled" if done == submitted else "partial" if done else "no_capacity"
            )
        filled += done
        attempts.append(
            Attempt(
                bar.start,
                _clock((i + 1) * n),
                part,
                children,
                done,
                bar.open if done else None,
                status,
            )
        )
    return Result(tuple(attempts), qty - filled)
