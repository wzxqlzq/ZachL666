"""Regenerate 016 past-only daily prices, breakout ATR and exit flag. No account outcomes."""

import duckdb
import numpy as np
from collections import defaultdict
from settings import days, names, acts, di, si, DATA, ROOT, sha


def quotes():
    """Compute past-only channel and signal ATR per symbol, retaining compact daily decisions."""
    out = np.zeros((len(days), len(names), 4))
    with duckdb.connect(config={"threads": 1, "memory_limit": "96MB"}) as db:
        for j in range(0, len(names), 24):
            chunk = names[j : j + 24]
            bars = defaultdict(dict)
            cur = db.execute(
                """select symbol,d,o,h,l,c from read_parquet(?) where quality not in ('suspended','quarantine','no_volume') and v>0 and symbol in (select unnest(?))""",
                [str(DATA / "CN.parquet"), chunk],
            )
            while part := cur.fetchmany(6000):
                for s, d, o, h, lw, c in part:
                    bars[s][d.isoformat()] = tuple(round(x, 2) for x in (o, h, lw, c))
            for s, b in bars.items():
                past = []
                for d in sorted(set(b) | set(acts[s])):
                    if d in acts[s]:
                        mul = float(acts[s][d]["multiplier"])
                        past = [tuple(round(x * mul, 10) for x in z) for z in past]
                    if d not in b:
                        continue
                    o, h, lw, c = b[d]
                    atr = 0.0
                    down = False
                    if len(past) == 55:
                        down = c < min(r[1] for r in past[-20:])
                        if c > max(r[0] for r in past):
                            atr = (
                                sum(
                                    max(y[0] - y[1], abs(y[0] - x[2]), abs(y[1] - x[2]))
                                    for x, y in zip(
                                        past[-21:-1], past[-20:], strict=True
                                    )
                                )
                                / 20
                            )
                    if d in di:
                        out[di[d], si[s]] = (o, c, atr, down)
                    past = (past + [(h, lw, c)])[-55:]
    return out


assert (
    sha(DATA / "CN.parquet")
    == "3cb95669f95af62c9b50e2db7c4e0af6148e10d370af32df91962a90e0f2031a"
)
x = quotes()
file = ROOT / "prices.npz"
np.savez_compressed(file, bars=x)
(ROOT / "prices.sha256").write_text(sha(file))
print(
    x.shape,
    int((x[:, :, 0] > 0).sum()),
    int((x[:, :, 2] > 0).sum()),
    file.stat().st_size,
)
