"""Daily concentration inside the long book using point-in-time information only."""

from collections import defaultdict
from itertools import groupby
import csv
import numpy as np
from settings import OUT, write, read
from market import codes, prior, si, asof, snap, correlation


def estimate(d, stocks):
    # Pairwise sufficient statistics. Force paired samples on both sides of any gap.
    x = prior(d)[[si[s] for s in stocks]]
    m = np.isfinite(x).astype(float)
    x = np.nan_to_num(x)
    n = m @ m.T
    t = x @ m.T
    q = (x * x) @ m.T
    v = np.maximum(n * q - t * t, 0)
    denom = np.sqrt(v * v.T)
    r = np.divide(
        n * (x @ x.T) - t * t.T,
        denom,
        out=np.full_like(n, np.nan),
        where=(n >= 40) & (denom > 0),
    )
    if len(stocks) >= 2:
        check, _ = correlation(d, stocks[0], stocks[1])
        if check is None:
            assert np.isnan(r[0, 1])
        else:
            assert abs(check - r[0, 1]) < 1e-7
    return r


seen = set()
out = []
with (OUT / "holdings.csv").open(encoding="utf-8-sig") as f:
    for d, group in groupby(csv.DictReader(f), key=lambda x: x["day"]):
        assert d not in seen
        seen.add(d)
        books = defaultdict(dict)
        for h in group:
            books[h["key"], h["arm"]][h["symbol"]] = float(h["market_value"])
        stocks = sorted(set().union(*books.values()))
        rho = estimate(d, stocks)
        idx = {s: i for i, s in enumerate(stocks)}
        for (k, a), mv in books.items():
            total = sum(mv.values())
            parts = defaultdict(float)
            unk = 0
            for s, v in mv.items():
                sector = codes(d).get(s)
                if not sector:
                    unk += v
                else:
                    parts[sector] += v
            known = total - unk
            pairs = 0
            high = 0
            weighted = 0
            pair_total = 0
            for s, v in mv.items():
                for t, w in mv.items():
                    if s >= t:
                        continue
                    pair_total += v * w
                    val = rho[idx[s], idx[t]]
                    if np.isfinite(val):
                        pairs += v * w
                        weighted += v * w * val
                        if val >= 0.70:
                            high += v * w
            out.append(
                dict(
                    key=k,
                    arm=a,
                    day=d,
                    asof=asof[d],
                    snap=snap[d],
                    stocks=len(mv),
                    industries=len(parts),
                    industry_top_pct=max(parts.values()) / known * 100
                    if known > 0.01
                    else "",
                    industry_hhi=sum((x / known) ** 2 for x in parts.values())
                    if known > 0.01
                    else "",
                    unknown_pct=unk / total * 100,
                    corr=weighted / pairs if pairs else "",
                    high_pair_pct=100 * high / pairs if pairs else "",
                    pair_coverage_pct=100 * pairs / pair_total if pair_total else "",
                )
            )
assert len(out) == sum(int(r["count"]) > 0 for r in read(OUT / "breadth.csv"))
write("concentration.csv", out)
print("invested days", len(out), "valid corr days", sum(r["corr"] != "" for r in out))
