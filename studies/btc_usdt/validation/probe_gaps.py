from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from binance_um import Source

src = Source(Path(sys.argv[1]))
t = 1567969200000
for name, params in [
    ("continuousKlines", dict(pair="BTCUSDT", contractType="PERPETUAL", interval="1m")),
    ("klines", dict(symbol="BTCUSDT", interval="1m")),
    ("klines", dict(symbol="BTCUSDT", interval="3m")),
    ("aggTrades", dict(symbol="BTCUSDT")),
]:
    try:
        start, end = (
            (t, t + 59999)
            if name == "aggTrades"
            else (t - 2 * 60000, t + 4 * 60000 - 1)
        )
        print(
            name,
            params,
            str(src.api(name, startTime=start, endTime=end, **params))[:800],
            flush=True,
        )
    except Exception as exc:
        print(exc)
