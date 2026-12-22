"""Net account measures, 252-session annualization and overlapping monthly windows."""

import numpy as np
from settings import days, di, plan


def ratio(x):
    return float(np.sqrt(252) * x.mean() / x.std(ddof=1))


def metrics(key, scheme, curve, period, rolling=None):
    i = 0 if period == "all" else di["2022-01-04"]
    v = np.array([1e7] + [float(t["equity"]) for t in curve])[i:]
    rets = np.diff(v) / v[:-1]
    dd = v / np.maximum.accumulate(v) - 1
    hit = int(np.argmin(dd))
    high = int(np.argmax(v[: hit + 1]))
    windows = []
    for end in range(756, len(v)):
        j = i + end - 1
        if j == len(days) - 1 or days[j][:7] != days[j + 1][:7]:
            x = ratio(rets[end - 756 : end])
            windows.append(x)
            if rolling is not None:
                rolling.append(
                    dict(key=key, scheme=scheme, period=period, end=days[j], sharpe=x)
                )
    b = curve[i:]
    held = [r for r in b if int(r["count"])]
    return dict(
        scheme=scheme,
        period=period,
        opening=v[0],
        closing=v[-1],
        annual=(v[-1] / v[0]) ** (252 / len(rets)) - 1,
        sharpe=ratio(rets),
        drawdown=dd.min(),
        key=key,
        group="main" if scheme in plan["schemes"] else "extension",
        start=days[i],
        end=days[-1],
        profit=v[-1] - v[0],
        total=v[-1] / v[0] - 1,
        volatility=np.std(rets, ddof=1) * np.sqrt(252),
        peak=days[high + i - 1] if high + i else "opening",
        trough=days[hit + i - 1] if hit + i else "opening",
        windows=len(windows),
        hits=sum(x > 1 for x in windows),
        above_one=sum(x > 1 for x in windows) / len(windows),
        rolling_min=min(windows),
        rolling_median=np.median(windows),
        usage=np.mean([float(r["market"]) / float(r["equity"]) for r in b]),
        flat=len(b) - len(held),
        names=np.mean([int(r["count"]) for r in b]),
        effective=np.mean([float(r["effective"]) for r in held]),
        top_net=np.mean([float(r["top"]) for r in held]),
    )
