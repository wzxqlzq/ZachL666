"""Same historical two-name new-order gate as 017."""

from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta
from settings import SRC, read, days

sectors = defaultdict(dict)
for r in read(SRC / "industry.csv"):
    sectors[r["snap_date"]][r["symbol"]] = r["code"]
snaps = sorted(sectors)
snap = {}
for prev, d in zip(["2016-12-30"] + days[:-1], days, strict=True):
    cutoff = (date.fromisoformat(prev) - timedelta(days=31)).isoformat()
    idx = bisect_right(snaps, cutoff) - 1
    assert idx >= 0
    snap[d] = snaps[idx]


def test(d, s, holdings):
    codes = sectors[snap[d]]
    code = codes.get(s, "")
    peers = sorted(t for t in holdings if code and codes.get(t) == code)
    return dict(
        snap=snap[d],
        industry=code,
        matching=",".join(peers),
        industry_flag=len(peers) >= 2,
    )
