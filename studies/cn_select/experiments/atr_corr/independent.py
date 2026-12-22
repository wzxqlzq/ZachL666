"""Second implementation from PIT bars. No engine, model or simulator calls."""

from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from math import floor, isclose, sqrt
from statistics import mean, stdev
import duckdb
import json
import itertools
import csv
from datetime import date, timedelta
from statistics import correlation, StatisticsError
from functools import lru_cache
from settings import specs, read, write, OUT, DATA, SRC

days = [r["day"] for r in read(DATA / "CN_sessions.csv")]
sched = {
    k: {
        r["effective"]: set(r["symbols"].split(","))
        for r in read(SRC / "schedules" / (k + ".csv"))
    }
    for k in specs
}
names = sorted(set().union(*(v for table in sched.values() for v in table.values())))
acts = defaultdict(dict)
subscribe = defaultdict(dict)
for row in read(DATA / "cn_actions.csv"):
    acts[row["symbol"]][row["ex"]] = row
    if row["subscribe"]:
        subscribe[row["subscribe"]][row["symbol"]] = row
ends = defaultdict(set)
settle = defaultdict(dict)
for row in read(DATA / "CN_securities.csv"):
    if row["end_exclusive"]:
        ends[row["end_exclusive"]].add(row["symbol"])
        settle[row["settlement"]][row["symbol"]] = float(row["recovery"] or 0)


def quotes():
    """Compute past-only channel and signal ATR per symbol, retaining compact daily decisions."""
    out = {s: {} for s in names}
    with duckdb.connect(config={"threads": 1, "memory_limit": "96MB"}) as db:
        calendar.extend(
            str(r[0])
            for r in db.execute(
                "select distinct d from read_parquet(?) where d < '2017-01-03' and v>0 order by d",
                [str(DATA / "CN.parquet")],
            ).fetchall()
        )
        calendar.extend(days)
        for j in range(0, len(names), 24):
            chunk = names[j : j + 24]
            bars = defaultdict(dict)
            cur = db.execute(
                """select symbol,d,o,h,l,c from read_parquet(?) where quality not in ('suspended','quarantine','no_volume') and v>0 and symbol in (select unnest(?))""",
                [str(DATA / "CN.parquet"), chunk],
            )
            while part := cur.fetchmany(6000):
                for s, d, o, h, lw, c in part:
                    bars[s][d.isoformat()] = tuple(round(x, 2) for x in (o, h, lw, c))
            for s, b in bars.items():
                prev = None
                for dt in calendar:
                    c = b.get(dt, (None, None, None, None))[-1]
                    if c and prev:
                        adjusted = prev * float(
                            acts[s].get(dt, {}).get("multiplier", 1)
                        )
                        moves[s][dt] = (c - adjusted) / adjusted
                    prev = c
                past = []
                for d in sorted(set(b) | set(acts[s])):
                    if d in acts[s]:
                        mul = float(acts[s][d]["multiplier"])
                        past = [tuple(round(x * mul, 10) for x in z) for z in past]
                    if d not in b:
                        continue
                    o, h, lw, c = b[d]
                    atr = 0.0
                    down = False
                    if len(past) == 55:
                        down = c < min(r[1] for r in past[-20:])
                        if c > max(r[0] for r in past):
                            atr = (
                                sum(
                                    max(y[0] - y[1], abs(y[0] - x[2]), abs(y[1] - x[2]))
                                    for x, y in zip(
                                        past[-21:-1], past[-20:], strict=True
                                    )
                                )
                                / 20
                            )
                    if d >= days[0]:
                        out[s][d] = (o, c, atr, down)
                    past = (past + [(h, lw, c)])[-55:]
    return out


def cny(q, rate):
    return float(
        (Decimal(q) * Decimal(rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    )


def same(a, b, atol=0.00002):
    assert isclose(float(a), float(b), rel_tol=1e-10, abs_tol=atol), (a, b)


calendar = []
moves = defaultdict(dict)
sectors = defaultdict(dict)
for t in read(SRC / "industry.csv"):
    assert (not t["code"] and not t["label"]) or t["label"].startswith(t["code"])
    sectors[t["snap_date"]][t["symbol"]] = t["label"][:3]


@lru_cache(18000)
def pair(d, s, t):
    y = offset[d]
    common = [dt for dt in calendar[y - 60 : y] if dt in moves[s] and dt in moves[t]]
    if len(common) < 40:
        return None
    try:
        return correlation(
            [moves[s][dt] for dt in common], [moves[t][dt] for dt in common]
        )
    except StatisticsError:
        return None


def gate(d, s, pos, arm):
    snap = latest[d]
    codes = sectors[snap]
    code = codes.get(s, "")
    count = sum(codes.get(t) == code for t in pos) if code else 0
    rho = max((r for t in pos if (r := pair(d, s, t)) is not None), default=None)
    flags = []
    if "I" in arm and count >= 2:
        flags.append("industry")
    if "R" in arm and rho is not None and rho >= 0.70:
        flags.append("correlation")
    return ("+".join(flags), snap, count, rho)


def sizing(arm, old, net, unit, px, first):
    if arm == "C":
        return old
    n = min(net / (400 * unit), net / (20 * px))
    return floor(min(n, old if first else n) / 100) * 100


def simulate(k, arm, fund):
    nav = 1e7
    cash = 1e7
    risk = 0.005
    pos = {}
    pending = {}
    sells = {}
    queued = {}
    delayed = defaultdict(float)
    rights = {}
    finished = {}
    expired = set()
    decisions = []
    adds = []
    equity = []
    elig = []

    def finish(s, d, price, why):
        v = pos.pop(s)
        net = (
            v["q"] * price * (0.9995 if why not in ("", "terminal") else 1)
            - v["paid"]
            + v["income"]
        )
        finished[s, v["entry"]] = (d, why, v["level"], v["stop"], net, v["peak"])
        return v["q"] * price * (0.9995 if why != "terminal" else 1)

    for d in days:
        if d in sched[k]:
            pool = sched[k][d]
            pending = {s: v for s, v in pending.items() if s in pool}
        expired.update(ends[d])
        pending = {s: v for s, v in pending.items() if s not in expired}
        for dt in list(delayed):
            if dt <= d:
                cash += delayed.pop(dt)
        for s in pos.keys() & subscribe[d].keys():
            r = subscribe[d][s]
            qty = int(Decimal(r["rights"]) * pos[s]["q"])
            debit = cny(qty, r["price"])
            if qty and cash >= debit:
                rights[s] = (qty, debit)
                cash -= debit
        for s in set(pos) | set(pending):
            act = acts[s].get(d)
            if not act:
                continue
            mul = float(act["multiplier"])
            if s in pending:
                pending[s]["n"] *= mul
            if s in pos:
                v = pos[s]
                v["blocked"] = True
                v["stop"] = round(v["stop"] * mul, 10)
                v["mark"] = round(v["mark"] * mul, 10)
                v["unit"] *= mul
                inc = cny(v["q"], act["cash"])
                v["income"] += inc
                if act["payment"] > d:
                    delayed[act["payment"]] += inc
                else:
                    cash += inc
                n, pre = rights.pop(s, (0, 0))
                v["paid"] += pre
                n += int(v["q"] * (Decimal(act["bonus"]) + Decimal(act["transfer"])))
                if n:
                    v["q"] += n
                    v["lock"] = max(v["lock"], act["listing"])
        for s, px in settle[d].items():
            if s in pos:
                cash += finish(s, d, px, "terminal")
                sells.pop(s, None)
        for s in sorted(sells):
            if d in raw[s] and d >= pos[s]["lock"] and s not in expired:
                cash += finish(s, d, raw[s][d][0] * 0.9995, sells.pop(s))
        for s in sorted(pending):
            if d not in raw[s]:
                continue
            val = pending.pop(s)
            price = raw[s][d][0] * 1.0005
            cap = floor(val["budget"] / (2 * val["n"]) / 100) * 100
            req = sizing(arm, cap, nav, val["n"], price, True)
            blocked, snap, count, rho = gate(d, s, pos, arm)
            n = 0 if blocked else min(req, int(cash // (price * 1.0005 * 100)) * 100)
            decisions.append(
                (
                    d,
                    s,
                    val["sig"],
                    cap,
                    n,
                    val["n"],
                    req,
                    nav,
                    blocked,
                    snap,
                    count,
                    rho,
                )
            )
            if n:
                assert s not in pos
                debit = n * price * 1.0005
                cash -= debit
                pos[s] = dict(
                    entry=d,
                    n=val["n"],
                    cap=cap,
                    level=1,
                    last=price,
                    blocked=False,
                    q=n,
                    stop=max(0.0, price - 2 * val["n"]),
                    unit=price,
                    peak=-1e5,
                    mark=price,
                    income=0.0,
                    paid=debit,
                    lock="",
                )
        for s in sorted(queued):
            v = pos[s]
            n = 0
            if v["blocked"]:
                cause = "ex"
            elif s not in pool:
                cause = "left_pool"
            elif d not in raw[s]:
                cause = "no_quote"
            else:
                px = raw[s][d][0] * 1.0005
                if px < v["last"]:
                    cause = "below_last"
                else:
                    req = sizing(arm, v["cap"], nav, v["n"], px, False)
                    n = min(req, int(cash // (px * 1.0005 * 100)) * 100)
                    cause = (
                        "below_lot"
                        if req == 0
                        else "full"
                        if n == req
                        else "partial"
                        if n
                        else "cash"
                    )
                    if n:
                        v["stop"] = max(v["stop"], px - 2 * v["n"])
                        v["q"] += n
                        v["last"] = px
                        v["level"] += 1
                        debit = n * px * 1.0005
                        v["paid"] += debit
                        cash -= debit
            adds.append(
                (s, v["entry"], queued[s][0], d, queued[s][1], n, cause, v["stop"])
            )
        queued = {}
        for s, v in pos.items():
            if d in raw[s] and s not in expired:
                v["mark"] = raw[s][d][1]
                v["peak"] = max(v["peak"], 100 * (v["mark"] / v["unit"] - 1))
        nav = (
            cash
            + sum(v["mark"] * v["q"] for v in pos.values())
            + sum(delayed.values())
            + sum(z[1] for z in rights.values())
        )
        equity.append((d, cash, nav, len(pos)))
        b = breadth[k, arm, fund, d]
        assert int(b["count"]) == len(pos) and nav > 0
        sizes = sorted([v["q"] * v["mark"] for v in pos.values()], reverse=True)
        weights = [x / sum(sizes) for x in sizes]
        same(b["effective"], 1 / sum(x * x for x in weights) if sizes else 0, 1e-9)
        same(b["top"], max(weights, default=0), 1e-9)
        same(b["top3"], sum(weights[:3]), 1e-9)
        same(b["top_nav"], max(sizes, default=0) / nav, 1e-9)
        observed = holdings.get((k, arm, d), {})
        assert pos.keys() == observed.keys()
        for ticker, v in pos.items():
            shares, amount = observed[ticker]
            assert v["q"] == shares
            same(v["q"] * v["mark"], amount)
            audit["holdings"] += 1
        audit["daily_weights"] += 1
        for s in sorted((pool | pos.keys()) - expired):
            if d not in raw[s] or s in pending or s in sells:
                continue
            _, px, atr, down = raw[s][d]
            if s not in pos:
                if atr > 0:
                    pending[s] = dict(budget=risk * nav, n=atr, sig=d)
            else:
                v = pos[s]
                if px <= v["stop"]:
                    sells[s] = "fixed_stop"
                elif down:
                    sells[s] = "breakdown"
                elif v["level"] < 4 and px >= v["last"] + 0.5 * v["n"]:
                    cause = (
                        "ex"
                        if v["blocked"]
                        else ("left_pool" if s not in pool else "sent")
                    )
                    elig.append((s, v["entry"], d, v["level"] + 1, cause))
                    if cause == "sent":
                        queued[s] = d, v["level"] + 1
    for s in sorted(queued):
        adds.append(
            (s, pos[s]["entry"], queued[s][0], "", queued[s][1], 0, "expired", "")
        )
    for s in list(pos):
        finish(s, "", pos[s]["mark"], "")
    return finished, decisions, adds, equity, elig


raw = quotes()
offset = {d: i for i, d in enumerate(calendar)}
latest = {
    d: max(
        dt
        for dt in sectors
        if dt
        <= (
            date.fromisoformat(calendar[offset[d] - 1]) - timedelta(days=31)
        ).isoformat()
    )
    for d in days
}
holdings = defaultdict(dict)
with (OUT / "holdings.csv").open(encoding="utf-8-sig") as fh:
    for r in csv.DictReader(fh):
        holdings[r["key"], r["arm"], r["day"]][r["symbol"]] = (
            int(r["shares"]),
            float(r["market_value"]),
        )
print("Raw channels checked for", len(raw), "symbols")


@lru_cache(None)
def source(name):
    return read(OUT / (name + ".csv"))


breadth = {(r["key"], r["arm"], r["fund"], r["day"]): r for r in source("breadth")}
audit = Counter()
stats = []
outcomes = []
for k in specs:
    for arm, fund in itertools.product(("C", "F", "FI", "FR", "FIR"), ("finite",)):
        folder = OUT / fund / arm / k
        closed, fo, ao, eq, el = simulate(k, arm, fund)
        acct = read(folder / "equity_curve.csv")
        maxerr = 0.0
        print(k, arm, fund, len(closed), len(fo), len(ao), eq[-1])
        for (d, cash, nav, n), r in zip(eq, acct, strict=True):
            assert d == r["time"][:10] and n == int(r["positions"]), (k, arm, d, n, r)
            maxerr = max(
                maxerr, abs(nav - float(r["equity"])), abs(cash - float(r["cash"]))
            )
            assert maxerr < 0.005, (k, arm, d, cash, nav, maxerr)
            audit["cash_nav"] += 1
        orders = [
            r
            for r in source("first")
            if r["key"] == k and r["arm"] == arm and r["fund"] == fund
        ]
        for (d, s, sig, cap, n, unit, req, net, blocked, snap, count, rho), r in zip(
            fo, orders, strict=True
        ):
            assert (d, s, sig, cap, n) == (
                r["day"],
                r["symbol"],
                r["signal"],
                int(r["first_request"]),
                int(r["filled"]),
            )
            same(unit, r["n"], 1e-10)
            assert (
                req == int(r["requested"])
                and r["asof"] == calendar[offset[d] - 1]
                and snap == r["snap"]
            )
            same(net, r["previous_equity"])
            assert int(r["same_count"]) == count
            if rho is None:
                assert r["max_corr"] == ""
            else:
                same(rho, r["max_corr"], 1e-9)
            if blocked:
                assert r["reason"] == blocked
            else:
                assert r["reason"] in (
                    "full",
                    "cash_limited",
                    "insufficient_cash",
                    "risk_below_lot",
                )
            audit["gate_decisions"] += 1
            audit["new_orders"] += 1
        orders = [
            r
            for r in source("add_orders")
            if r["key"] == k and r["arm"] == arm and r["fund"] == fund
        ]
        for (s, ent, sig, d, lev, n, why, stop), r in zip(
            sorted(ao),
            sorted(orders, key=lambda q: (q["symbol"], q["entry"], q["signal"])),
            strict=True,
        ):
            assert (s, ent, sig, d, lev, n, why) == (
                r["symbol"],
                r["entry"],
                r["signal"],
                r["day"],
                int(r["level"]),
                int(r["filled"]),
                r["reason"],
            )
            if d:
                same(stop, r["stop"], 1e-9)
            audit["add_orders"] += 1
            audit["add_fills"] += int(n > 0)
        eligible = [
            (q["symbol"], q["entry"], q["signal"], int(q["level"]), q["reason"])
            for q in source("eligibility")
            if q["key"] == k and q["arm"] == arm and q["fund"] == fund
        ]
        assert sorted(el) == sorted(eligible)
        audit["eligibility"] += len(el)
        trades = read(folder / "trades.csv")
        assert len(closed) == len(trades)
        for t in trades:
            s, d = t["symbol"], t["entry_time"][:10]
            end, why, lev, stop, net, peak = closed[s, d]
            assert end == t["exit_time"][:10] and why == t["exit_reason"]
            same(stop, t["stop"], 1e-9)
            same(net, t["net_pnl"])
            audit["trades"] += 1
            outcomes.append(
                dict(
                    key=k,
                    arm=arm,
                    fund=fund,
                    symbol=s,
                    entry=d,
                    exit=end,
                    levels=lev,
                    peak=peak,
                    pnl=net,
                )
            )
        for p in ["2022+", "full"]:
            i = 0 if p == "full" else days.index("2022-01-04")
            v = ([1e7] + [r[2] for r in eq])[i:]
            rets = [t / u - 1 for t, u in zip(v[1:], v[:-1], strict=True)]
            peak = v[0]
            dd = 0.0
            for level in v:
                peak = max(peak, level)
                dd = min(dd, level / peak - 1)
            stats.append(
                dict(
                    key=k,
                    arm=arm,
                    fund=fund,
                    period=p,
                    initial=v[0],
                    final=v[-1],
                    ret=100 * (v[-1] / v[0] - 1),
                    sharpe=sqrt(252) * mean(rets) / stdev(rets),
                    dd=100 * dd,
                    max_error=maxerr,
                )
            )
write("independent.csv", stats)
write("independent_trades.csv", outcomes)
(OUT / "raw_check.json").write_text(json.dumps(dict(audit), indent=2))
print(dict(audit))
