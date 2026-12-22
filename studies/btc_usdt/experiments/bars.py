"""BTCUSDT UM 1m bars. One lossless, byte-shuffled NumPy array per UTC month."""

from pathlib import Path
import io
import lzma

import numpy as np
import polars as pl

NAMES = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "quote_volume",
    "trades",
    "taker_buy_volume",
    "taker_buy_quote_volume",
)
SCALES = (0, 2, 2, 2, 2, 3, 5, 0, 3, 5)
DAILY_SCALES = (*SCALES[:6], 8, *SCALES[7:])
MINUTE = 60_000


def encode(values: np.ndarray) -> bytes:
    """Input and decoded values are [field, bar] exact integers in SCALES units."""
    t, o, h, low, c, v, q, n, buy, bq = values
    # Most quote turnover is explained by price x quantity. Keep exact residuals.
    price = (o + h + low + c) // 4
    prev = np.r_[np.int64(0), c[:-1]]
    a = np.array(
        [
            np.diff(t, prepend=0),
            o - prev,
            h - np.maximum(o, c),
            np.minimum(o, c) - low,
            c - o,
            v,
            q - v * price,
            n,
            buy,
            bq - buy * price,
        ],
        dtype="<i8",
    )
    # Later tick sizes often permit another exact factor of ten.
    divisor = np.where((a % 10 == 0).all(axis=1), 10, 1)[:, None]
    a //= divisor
    a = np.concatenate([divisor, a], axis=1).astype("<i8")
    # Keep small signed differences in the lowest byte planes.
    for i in (1, 4, 6, 9):
        a[i] = (a[i] << 1) ^ (a[i] >> 63)
    stream = io.BytesIO()
    np.save(
        stream,
        a.view("u1").reshape(len(a), -1, 8).transpose(0, 2, 1).copy(),
        allow_pickle=False,
    )
    return lzma.compress(stream.getvalue(), preset=2)


def decode(payload: bytes) -> np.ndarray:
    planes = np.load(io.BytesIO(lzma.decompress(payload)), allow_pickle=False)
    a = planes.transpose(0, 2, 1).copy().view("<i8")[:, :, 0]
    for i in (1, 4, 6, 9):
        a[i] = (a[i] >> 1) ^ -(a[i] & 1)
    a = a[:, 1:] * a[:, :1]
    dt, gap, up, down, change, v, qr, n, buy, bqr = a
    c = np.cumsum(gap + change)
    o = c - change
    h, low = np.maximum(o, c) + up, np.minimum(o, c) - down
    price = (o + h + low + c) // 4
    return np.array(
        [np.cumsum(dt), o, h, low, c, v, qr + v * price, n, buy, bqr + buy * price],
        dtype="<i8",
    )


def as_frame(values: np.ndarray, scales=SCALES) -> pl.DataFrame:
    """Integer Unix milliseconds in storage, UTC datetimes and exact decimals in use."""
    columns = {}
    for name, ar, scale in zip(NAMES, values, scales, strict=True):
        s = pl.Series(name, ar)
        if name == "open_time":
            s = s.cast(pl.Datetime("ms", "UTC"))
        elif scale:
            s = (s.cast(pl.Decimal(28, scale)) / (10**scale)).cast(
                pl.Decimal(20, scale)
            )
        columns[name] = s
    return pl.DataFrame(columns)


def read_month(data_dir: str | Path, month: str) -> pl.DataFrame:
    """Load one month e.g. read_month('results/btc_usdt/006/data', '2024-01')."""
    path = Path(data_dir) / "1m" / f"{month}.npy.xz"
    return as_frame(decode(path.read_bytes()))


def iter_months(data_dir: str | Path, start: str, end: str):
    """Yield monthly DataFrames for an inclusive YYYY-MM interval. Fail on a missing month."""
    from datetime import date

    current = date.fromisoformat(start + "-01")
    last = date.fromisoformat(end + "-01")
    if current > last:
        raise ValueError("start > end")
    while current <= last:
        yield read_month(data_dir, current.strftime("%Y-%m"))
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
