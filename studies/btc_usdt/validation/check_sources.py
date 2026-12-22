"""Live endpoint and exact storage checks, without writing market data."""

from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from binance_um import Source, integers, MINUTE, utc
from bars import as_frame, decode, encode

run = Path(sys.argv[1])
src = Source(run)
for t, end, monthly in [
    (1567965420000, 1568055420000, False),
    (1577836800000, 1580515200000, True),
    (1793491200000, 1796083200000, True),
]:
    df = src.fetch("klines", "1m", MINUTE, t, end, monthly)
    ar = integers(df)
    payload = encode(ar)
    a = decode(payload)
    np.testing.assert_array_equal(ar, a)
    frame = as_frame(a)
    for i, name in enumerate(frame.columns):
        np.testing.assert_array_equal(
            frame[name].to_physical().cast(int).to_numpy(), ar[i]
        )
    print(utc(t), len(df), len(payload), frame.row(0), flush=True)
for t, end, monthly in [
    (1577101500000, 1577836800000, False),
    (1577836800000, 1580515200000, True),
]:
    df = src.fetch("markPriceKlines", "15m", 15 * MINUTE, t, end, monthly)
    print(utc(t), len(df), integers(df, True)[:, 0], flush=True)
print(src.missing)
