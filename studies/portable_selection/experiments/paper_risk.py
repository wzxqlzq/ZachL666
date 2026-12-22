"""Post-freeze diagnostic. Resample synchronized circular blocks. No re-selection."""

from pathlib import Path
import sys
import numpy as np
from .common import seal, guard, write, dump, load
from .paper_feed import PINS
from .paper_stress import KEY
from .cn_analysis import MODES, metrics
from .transfer_replay import POOLS


def simulation(arr, block, n=5000):
    days, arms = arr.shape
    rng = np.random.default_rng([20261221, block, 8])
    out = np.empty((n, arms, 2))
    for i in range(0, n, 50):
        u = min(50, n - i)
        starts = rng.integers(days, size=(u, (days + block - 1) // block))
        idx = (starts[:, :, None] + np.arange(block)) % days
        r = arr[idx.reshape(u, -1)[:, :days]]
        sr = r.mean(axis=1) / r.std(axis=1, ddof=1) * np.sqrt(252)
        nav = np.concatenate([np.ones((u, 1, arms)), np.cumprod(1 + r, axis=1)], axis=1)
        dd = 1 - np.min(nav / np.maximum.accumulate(nav, axis=1), axis=1)
        if i == 0:
            for j in range(arms):
                q = metrics(nav[0, :, j])
                np.testing.assert_allclose(
                    [q["sharpe"], q["mdd"]], [sr[0, j], dd[0, j]], atol=1e-10
                )
        out[i : i + u, :, 0] = sr
        out[i : i + u, :, 1] = dd
    return out


def run(root, storage):
    guard(root)
    base = storage / "063"
    assert seal(base) == PINS["063"] and load(base / "gate.json")["ok"]
    cols = [(a, m) for a in POOLS for m in MODES]
    with np.load(base / "curves.npz") as z:
        nav = np.column_stack([z[f"base_0_{a}_{KEY}_{m}"] for a, m in cols])
    r = np.diff(nav, axis=0) / nav[:-1]
    assert r.shape == (2364, 4)
    rows = []
    for size in [60, 20, 120]:
        out = simulation(r, size)
        for j, (a, m) in enumerate(cols):
            sr, dd = out[:, j, :].T
            rows.append(
                dict(
                    pool=a,
                    mode=m,
                    block=size,
                    n=len(sr),
                    breach=int((dd > 0.30).sum()),
                    share=(dd > 0.30).mean(),
                    dd_median=np.median(dd),
                    dd_p95=np.quantile(dd, 0.95),
                    sr025=np.quantile(sr, 0.025),
                    sr975=np.quantile(sr, 0.975),
                )
            )
    write(root / "sequence.csv", rows)
    dump(
        root / "method.json",
        dict(
            seed=[20261221, "block", 8],
            days=len(r),
            sample="circular paired blocks with replacement",
            pin=PINS["063"],
        ),
    )
    print(
        "diagnostic",
        len(rows),
        [
            round(x["share"], 4)
            for x in rows
            if x["pool"] == "CSI" and x["mode"] == "guard02"
        ],
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
