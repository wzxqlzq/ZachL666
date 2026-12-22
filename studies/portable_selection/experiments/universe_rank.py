"""Cache only ordinal factor ranks; validate raw market and original names."""

import sys
from pathlib import Path
import numpy as np
from .common import guard, seal
from .compare import PIN
from .panel import identify, raw


def compute(root, storage):
    guard(root)
    assert seal(storage / "002") == PIN
    meta, bars = raw(storage / "001")
    with np.load(storage / "002/WIDE.npz") as z:
        starts = z["starts"]
        vol = z["vol"]
    vals = np.full((*vol.shape, 3), np.nan)
    for k, s in enumerate(meta["names"]):
        if s == "689009.SSE":
            continue
        ts = np.flatnonzero(bars[:, k]["c"])
        if len(ts) < 100:
            continue
        r = bars[ts, k]
        info = identify(
            ts,
            np.column_stack([r[key] for key in "ohlc"]) / 100,
            [],
            starts,
            r["p"] / 100,
        )
        if info is not None:
            vals[info[0], k] = info[2]
        if k % 1000 == 0:
            print(k)
    assert np.array_equal(vol, vals[:, :, 0], equal_nan=True)
    ranks = np.zeros(vals.shape, dtype=np.uint16)
    for i, v in enumerate(vals):
        ok = np.isfinite(v[:, 0])
        ranks[i, ok] = 1 + np.argsort(np.argsort(v[ok], axis=0, kind="stable"), axis=0)
    np.savez_compressed(root / "scores.npz", ranks=ranks)
    print("factor ranks", ranks.shape)


if __name__ == "__main__":
    compute(*map(Path, sys.argv[1:]))
