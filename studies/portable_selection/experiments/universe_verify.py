"""Replay the standalone roster on original daily bars and audit the restart paths."""

import sys
import os
from pathlib import Path
import duckdb
import numpy as np
from studies.manage import digest
from .common import guard, seal, DB_SHA, read, write
from .compare import PIN
from .universe_quality import BOOK
from .universe_review import LEDGER
from .universe_restart import CANDIDATES, MODES
from ..strategies.universe import select_pool

COLD = "59c9a9632511fdd390afc088f9d5cd797c875cf6b910102f64e4057017385f0a"
TEST = "51eff4397b56b66a0c94be398fe95b9a8603dcd7edea3d6977ea3eb3b53f85ab"
REVIEW = "9863ed92b1cb6df406b834b4babed018453512de23b77640ccb3fba09348b977"


def check(root, storage, db):
    guard(root)
    assert digest(db) == DB_SHA
    for k, h in (
        ("002", PIN),
        ("034", BOOK),
        ("036", LEDGER),
        ("038", COLD),
        ("039", REVIEW),
        ("040", TEST),
    ):
        assert seal(storage / k) == h
    with (
        np.load(storage / "036/nav.npz") as reference,
        np.load(storage / "038/nav.npz") as cold,
    ):
        for y, prefix in [(2017, "L_"), (2019, "")]:
            for name in CANDIDATES:
                for m in MODES:
                    assert np.array_equal(
                        reference[f"base__{prefix}{name}__{m}"],
                        cold[f"base__{y}_{name}__{m}"],
                    )
    print("16 full curves from fresh books identical")
    summaries = []
    tests = read(storage / "038/restarts.csv")
    for a in CANDIDATES:
        for s in ("all", "three"):
            for m in MODES:
                local = [
                    x
                    for x in tests
                    if x["arm"] == a and x["period"] == s and x["case"] == m
                ]
                assert len(local) == (9 if s == "all" else 7)
                bad = max(float(r["mdd"]) for r in local)
                scores = [float(r["sharpe"]) for r in local]
                summaries.append(
                    dict(
                        arm=a,
                        period=s,
                        case=m,
                        count=len(local),
                        passnum=sum(float(r["mdd"]) <= 0.30 for r in local),
                        worst=bad,
                        year=local[np.argmin(scores)]["year"],
                        low=min(scores),
                        median=np.median(scores),
                        high=max(scores),
                    )
                )
    write(root / "restart_summary.csv", summaries)
    d = read(storage / "040/differences.csv")
    groups = {(x["source"], x["peer"]) for x in d}
    out = []
    details = []
    trades = read(storage / "039/split_trades.csv")
    for a, b in sorted(groups):
        aa = "CSI" if a == "bridge" else a
        target = b if a == "bridge" else a
        reasons = {
            (x["week"], x["symbol"]): x["reason"]
            for x in d
            if x["source"] == a and x["peer"] == b
        }
        for m in MODES:
            ts = [
                x
                for x in trades
                if x["arm"] == aa
                and x["case"] == m
                and x["target"] == target
                and x["bucket"] == "unique"
            ]
            for r in ts:
                r["reason"] = reasons[r["week"], r["symbol"]]
                details.append(r)
            for reason in ["eligibility", "rank"]:
                group = [x for x in ts if x["reason"] == reason]
                out.append(
                    dict(
                        arm=aa,
                        peer=b,
                        case=m,
                        reason=reason,
                        slots=list(reasons.values()).count(reason),
                        count=len(group),
                        net=sum(float(x["net"]) for x in group),
                    )
                )
    write(root / "differences.csv", out)
    write(root / "individual.csv", details)
    with np.load(storage / "002/WIDE.npz") as z:
        names = z["names"]
        eligible = z["all_eligible"]
        weeks = list(z["days"][z["starts"]])
    audit = []
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "memory_limit": "115MB",
            "threads": 1,
            "temp_directory": os.environ["TMPDIR"],
        },
    ) as con:
        dates = [
            str(x[0])
            for x in con.execute(
                "select calendar_date from trade_calendar where calendar_date between '2015-10-01' and '2026-09-24' and is_trading_day=1 order by 1"
            ).fetchall()
        ]
        assert [
            r[0]
            for r in con.execute(
                "select symbol||'.'||exchange from security_master order by 1"
            ).fetchall()
        ] == list(names)
        for r in read(storage / "034/reviews.csv"):
            if r["universe"] != "F300":
                continue
            i = weeks.index(r["week"])
            end = dates.index(r["week"])
            assert dates[end - 1] == r["asof"]
            data = [np.zeros((250, len(names))) for k in range(4)]
            q = con.execute(
                """with symbols as (select security_id,row_number() over(order by symbol||'.'||exchange)-1 as col from security_master),
            calendar as (select calendar_date trade_date,row_number() over(order by calendar_date)-1 as day_id from trade_calendar where calendar_date between ?::date and ?::date and is_trading_day=1)
            select day_id,col,close,volume,coalesce(turn,0) as turnover,coalesce(amount,0) as cash from bars join symbols using(security_id) join calendar using(trade_date)
            where tradestatus=1 and volume>0 and adjustflag='3' and trade_date between ?::date and ?::date""",
                [dates[end - 250], dates[end - 1]] * 2,
            ).fetchnumpy()
            for field, arr in zip(
                ["close", "volume", "turnover", "cash"], data, strict=True
            ):
                arr[q["day_id"], q["col"]] = q[field]
            del q
            pick = select_pool(names, *data, eligible[i])
            assert pick == r["members"].split(","), r["week"]
            n = ((data[1] > 0) & (data[2] > 0)).sum(0)
            count = int(np.sum(eligible[i] & (n >= 200) & (data[-1].sum(0) > 0)))
            audit.append(
                dict(
                    week=r["week"],
                    asof=r["asof"],
                    start=dates[end - 250],
                    eligible=int(eligible[i].sum()),
                    valid=count,
                    liquid=(count + 1) // 2,
                    count=len(pick),
                    retained=r["retained"],
                    changed=300 - int(r["retained"]) if r["retained"] else "",
                    match=len(pick),
                )
            )
            print(r["week"], count, len(pick))
            del data
    assert len(audit) == 20
    write(root / "roll.csv", audit)


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))
