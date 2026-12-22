"""Separate SQL cross-check of industry snapshot, outputs and denominators."""

import duckdb
from collections import Counter
from datetime import date
import json
import math
from settings import OUT, SRC, read, specs, plan, write
from pathlib import Path


def data(n):
    return read(OUT / (n + ".csv"))


def same(x, y):
    assert math.isclose(float(x), float(y), abs_tol=1e-5, rel_tol=1e-10)


def key(q):
    return q["symbol"], q["entry"]


names = sorted(
    {
        s
        for k in specs
        for r in read(SRC / "schedules" / (k + ".csv"))
        for s in r["symbols"].split(",")
    }
)
cut = read(SRC / "industry.csv")
p = Path("research_data/offline_20261217/cn/ashare_pit.duckdb")
with duckdb.connect(
    str(p), read_only=True, config={"threads": 1, "memory_limit": "96MB"}
) as db:
    cur = db.execute(
        """select snap_date,split_part(security_id,':',3)||'.'||split_part(security_id,':',2) as vt,trim(industry)
                  from industry where vt in (select unnest(?)) and snap_date>='2016-10-01' order by 1,2""",
        [names],
    )
    offset = 0
    while batch := cur.fetchmany(2000):
        for dt, s, ind in batch:
            r = cut[offset]
            assert (dt.isoformat(), s, (ind or "")[:3]) == (
                r["snap_date"],
                r["symbol"],
                r["code"],
            )
            offset += 1
    assert len(cut) == offset
summary = data("summary")
winners = {key(r) for r in read(SRC / "events.csv") if r["day50"] and r["exit"]}
first = data("first")
adds = data("add_fills")
legs = Counter((r["scheme"], key(r)) for r in adds)
assert len({(r["scheme"], r["day"], r["symbol"]) for r in adds}) == len(adds)
check = Counter()
coverage = []
for k in specs:
    for a in plan["arms"]:
        scheme = k + "_" + a
        folder = OUT / "finite" / a / k
        rows = {
            (r["symbol"], r["entry_time"][:10]): r for r in read(folder / "trades.csv")
        }
        active = [r for r in first if r["scheme"] == scheme]
        issued = read(folder / "orders.csv")
        hits = {
            (r["symbol"], r["time"][:10])
            for r in issued
            if r["side"] == "BUY" and r["status"] == "FILLED"
        }
        assert hits == set(rows)
        for r in active:
            assert r["asof"] < r["day"]
            assert (
                date.fromisoformat(r["asof"]) - date.fromisoformat(r["snap"])
            ).days >= 31
        for period in ("full", "2022+"):
            start = "2017" if period == "full" else "2022"
            m = next(
                q for q in summary if q["scheme"] == scheme and q["period"] == period
            )
            trials = [r for r in active if r["day"] >= start]
            coverage.append(
                dict(
                    scheme=scheme,
                    period=period,
                    orders=len(trials),
                    unknown=sum(not r["industry"] for r in trials),
                    missing_pairs=sum(int(r["invalid_pairs"]) for r in trials),
                    candidate_pairs=sum(int(r["held"]) for r in trials),
                    first_snapshot=min(r["snap"] for r in trials),
                    last_snapshot=max(r["snap"] for r in trials),
                    max_snapshot_age_days=max(
                        (
                            date.fromisoformat(r["asof"])
                            - date.fromisoformat(r["snap"])
                        ).days
                        for r in trials
                    ),
                )
            )
            target = [i for i in winners if i[1] >= start and i in hits]
            assert int(m["w_l1"]) == len(target)
            same(
                m["w_amount"],
                sum(
                    int(rows[i]["entry_shares"]) * float(rows[i]["entry_price"])
                    for i in target
                ),
            )
            same(m["w_pnl"], sum(float(rows[i]["net_pnl"]) for i in target))
            for n in [2, 3, 4]:
                assert int(m[f"w_l{n}"]) == sum(
                    legs[scheme, i] >= n - 1 for i in target
                )
            assert int(m["add_fills"]) == sum(
                r["scheme"] == scheme and r["day"] >= start for r in adds
            )
            check["matched_summary_rows"] += 1
write("coverage.csv", coverage)
check.update(
    industry_rows=len(cut),
    first_rows=len(first),
    actual_adds=len(adds),
    common_winners=len(winners),
)
(OUT / "audit.json").write_text(json.dumps(dict(check), indent=2))
print(dict(check))
