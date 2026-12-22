import numpy as np


def cross(x, y):
    # Missing returns are excluded pair by pair. At least 48 of 60 joint returns.
    u = np.isfinite(x).astype(float)
    v = np.isfinite(y).astype(float)
    x = np.nan_to_num(x)
    y = np.nan_to_num(y)
    n = u @ v.T
    s = x @ v.T
    t = u @ y.T
    den = np.sqrt(
        np.maximum(0, n * ((x * x) @ v.T) - s * s)
        * np.maximum(0, n * (u @ (y * y).T) - t * t)
    )
    return np.clip(
        np.divide(
            n * (x @ y.T) - s * t,
            den,
            out=np.ones_like(n),
            where=(n >= 48) & (den > 1.0e-14),
        ),
        -1,
        1,
    )


def first(scores, corr):
    chosen = []
    for _ in range(10):
        mask = np.ones(30, dtype=bool)
        mask[chosen] = False
        if chosen:
            mx = corr[:, chosen].max(axis=1)
            good = mask & (mx <= 0.80)
            mask = good if good.any() else (mask & (mx == mx[mask].min()))
        chosen.append(int(np.argmin(np.where(mask, scores, np.inf))))
    return chosen
