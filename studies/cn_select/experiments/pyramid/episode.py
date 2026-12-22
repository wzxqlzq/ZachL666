"""Post hoc: retain one 011 trend identity even after reentry and align with exact entries."""

import csv
import os
from pathlib import Path

root = Path(os.environ["CN_RUN"]) / "output"


def read(n):
    with (root / (n + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write(n, rows):
    with (root / (n + ".csv")).open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


trades = read("trades")
adds = read("add_fills")
result = []
summary = []
seen = set()
for q in read("winners"):
    k, a, s, d, end = [q[n] for n in ("key", "arm", "symbol", "entry", "ref_exit")]
    sub = sorted(
        [
            r
            for r in trades
            if r["key"] == k
            and r["arm"] == a
            and r["symbol"] == s
            and d <= r["entry"] < end
        ],
        key=lambda r: r["entry"],
    )
    for r in sub:
        t = k, a, s, r["entry"]
        assert t not in seen
        seen.add(t)
    lv = 0
    entries = []
    for r in sub:
        levels = 1 + sum(
            a == "C"
            and f["key"] == k
            and f["symbol"] == s
            and f["entry"] == r["entry"]
            and f["day"] < end
            for f in adds
        )
        lv = max(levels, lv)
        entries.append(r["entry"] + "(" + str(levels) + ")")
    result.append(
        dict(
            key=k,
            arm=a,
            symbol=s,
            ref_entry=d,
            ref_exit=end,
            exact=int(bool(q["levels"])),
            count=len(sub),
            entries="|".join(entries),
            max_level=lv,
            achieved50=int(any(r["day50"] and r["day50"] < end for r in sub)),
            past_exit=sum(not r["exit"] or r["exit"] > end for r in sub),
        )
    )
for k in ["R4_long", "TW8"]:
    for p in ["2022+", "full"]:
        for a in ["A", "C0", "C"]:
            z = [
                r
                for r in result
                if r["key"] == k
                and r["arm"] == a
                and (p == "full" or r["ref_entry"] >= "2022")
            ]
            summary.append(
                dict(
                    key=k,
                    arm=a,
                    period=p,
                    denom=len(z),
                    exact=sum(r["exact"] for r in z),
                    reentered=sum(r["count"] > 1 for r in z),
                    **{
                        f"l{i}": sum(r["max_level"] >= i for r in z)
                        for i in range(1, 5)
                    },
                    achieved50=sum(r["achieved50"] for r in z),
                )
            )
write("episode_entries", result)
write("episode_summary", summary)
