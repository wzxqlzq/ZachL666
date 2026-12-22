"""Lagged inputs only. Session d's estimate excludes both the open and close on d."""

from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
import duckdb
import numpy as np
from settings import DATA, SRC, read

days = [r["day"] for r in read(DATA / "CN_sessions.csv")]
tickers = sorted(
    {
        s
        for f in (SRC / "schedules").glob("*.csv")
        for r in read(f)
        for s in r["symbols"].split(",")
    }
)
si = {s: j for j, s in enumerate(tickers)}
sectors = defaultdict(dict)
for r in read(SRC / "industry.csv"):
    sectors[r["snap_date"]][r["symbol"]] = r["code"]
snaps = sorted(sectors)
with duckdb.connect(config={"threads": 1, "memory_limit": "80MB"}) as db:
    path = str(DATA / "CN.parquet")
    warm = [
        str(x[0])
        for x in db.execute(
            "select distinct d from read_parquet(?) where d < '2017-01-03' and v>0 order by d",
            [path],
        ).fetchall()
    ]
    calendar = warm + days
    di = {d: i for i, d in enumerate(calendar)}
    prices = np.full((len(si), len(calendar)), np.nan)
    cur = db.execute(
        "select symbol,d,c from read_parquet(?) where quality not in ('suspended','quarantine','no_volume') and v>0 and symbol in (select unnest(?))",
        [path, tickers],
    )
    while batch := cur.fetchmany(6000):
        for s, d, c in batch:
            prices[si[s], di[d.isoformat()]] = round(c, 2)
ratios = np.ones_like(prices)
for r in read(DATA / "cn_actions.csv"):
    if r["symbol"] in si and r["ex"] in di:
        ratios[si[r["symbol"]], di[r["ex"]]] *= float(r["multiplier"])
returns = prices[:, 1:] / (prices[:, :-1] * ratios[:, 1:]) - 1
del prices, ratios
asof = {d: calendar[di[d] - 1] for d in days}
snap = {
    d: snaps[
        bisect_right(
            snaps, (date.fromisoformat(asof[d]) - timedelta(days=31)).isoformat()
        )
        - 1
    ]
    for d in days
}
assert len(warm) >= 61 and all(
    (date.fromisoformat(asof[d]) - date.fromisoformat(snap[d])).days >= 31 for d in days
)


def codes(d):
    return sectors[snap[d]]


def prior(d):
    j = di[d] - 1
    return returns[:, j - 60 : j]


@lru_cache(maxsize=12000)
def correlation(d, s, t):
    z = prior(d)
    x, y = z[si[s]], z[si[t]]
    mask = np.isfinite(x) & np.isfinite(y)
    count = int(mask.sum())
    if count < 40:
        return None, count
    x = x[mask]
    y = y[mask]
    x = x - x.mean()
    y = y - y.mean()
    denom = ((x @ x) * (y @ y)) ** 0.5
    return (float((x @ y) / denom) if denom > 0 else None), count


def test(d, s, holdings):
    code = codes(d).get(s, "")
    matching = []
    maxr = -2
    peer = ""
    obs = 0
    unknown = 0
    for t in sorted(holdings):
        if code and codes(d).get(t) == code:
            matching.append(t)
        rho, n = correlation(d, s, t)
        if rho is None:
            unknown += 1
        elif rho > maxr:
            maxr = rho
            peer = t
            obs = n
    return dict(
        asof=asof[d],
        snap=snap[d],
        industry=code,
        matching=",".join(matching),
        same_count=len(matching),
        max_corr=maxr if peer else "",
        peer=peer,
        observations=obs,
        invalid_pairs=unknown,
        held=len(holdings),
        industry_flag=int(len(matching) >= 2),
        corr_flag=int(maxr >= 0.70),
    )
