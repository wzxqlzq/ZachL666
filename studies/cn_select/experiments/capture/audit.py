"""Reconcile signal-level states separately from independent episodes and actual trade dates."""

from collections import defaultdict, Counter
from bisect import bisect_right
import json
import duckdb
import numpy as np
from settings import OUT, ROOT, SRC, DATA, specs, read, write, digest


def rows(name):
    return read(OUT / (name + ".csv"))


def eq(q):
    return (q["symbol"], q["entry"])


def fetch(path):
    holdings = defaultdict(list)
    for r in read(path / "trades.csv"):
        holdings[r["symbol"]].append(
            (r["entry_time"][:10], r["exit_time"][:10] or "9999")
        )
    orders = {
        (r["symbol"], r["signal_time"][:10]): r
        for r in read(path / "orders.csv")
        if r["side"] == "BUY"
    }
    return holdings, orders


def reason(t, holdings, orders, chosen):
    s, d = t
    if any(a <= d < b for a, b in holdings[s]):
        return "held"
    if s not in chosen:
        return "not_selected"
    q = orders.get(t)
    if not q:
        return "other"
    return {
        "FILLED": "filled",
        "REJECTED": "cash" if q["reason"] == "insufficient_cash" else "other",
        "CANCELLED": "dropped",
        "EXPIRED": "expired",
    }[q["status"]]


periods = ["2022+", "full"]
funds = ["finite", "unlimited"]
days = [r["day"] for r in read(DATA / "CN_sessions.csv")]
pool = defaultdict(set)
for r in read(SRC / "base_candidates.csv"):
    pool[r["week"]].add(r["symbol"])
names = sorted(set().union(*pool.values()))
weeks = sorted(pool)
anchor = {d: weeks[bisect_right(weeks, d) - 1] for d in days}
watch = defaultdict(set)
for d in days:
    for s in pool[anchor[d]]:
        watch[s].add(d)
actions = {
    (q["symbol"], q["ex"]): float(q["multiplier"])
    for q in read(DATA / "cn_actions.csv")
}


# Rebuild *all* raw signals directly from calendar membership and high/close bars.
def all_signals():
    found = []
    with duckdb.connect(config={"threads": 1, "memory_limit": "90MB"}) as db:
        for j in range(0, len(names), 40):
            symbols = names[j : j + 40]
            raw = defaultdict(dict)
            cur = db.execute(
                """select symbol,d,h,c from read_parquet(?) where v>0 and quality not in ('suspended','quarantine','no_volume') and symbol in (select unnest(?))""",
                [str(DATA / "CN.parquet"), symbols],
            )
            while block := cur.fetchmany(10000):
                for s, d, h, c in block:
                    raw[s][str(d)] = (round(h, 2), round(c, 2))
            for s in symbols:
                highs = []
                for d in sorted(set(raw[s]) | {a for code, a in actions if code == s}):
                    if (s, d) in actions:
                        highs = [round(h * actions[s, d], 10) for h in highs]
                    if d in raw[s]:
                        h, c = raw[s][d]
                        if d in watch[s] and len(highs) == 55 and c > max(highs):
                            found.append((s, d))
                        highs.append(h)
                        highs = highs[-55:]
    return found


raw = all_signals()
events = {eq(v): v for v in rows("events")}
hold, order = fetch(OUT / "pool" / "W4")
assert set(order) <= set(raw)
repeat = {}
for t in set(raw) - set(order):
    s, d = t
    e = [a for a, b in hold[s] if a <= d < b]
    assert len(e) == 1, t
    repeat[t] = (s, e[0])
tally = Counter(repeat.values())
assert all(tally[t] == int(q["repeated"]) for t, q in events.items())
assert len(raw) == len(order) + len(repeat)
out = []
flat = []
diff = []
proof = defaultdict(dict)
for row in rows("attribution"):
    proof[row["key"], row["fund"]][eq(row)] = row
for k in specs:
    chosen = {
        r["effective"]: set(r["symbols"].split(","))
        for r in read(SRC / "schedules" / (k + ".csv"))
    }
    funded, original = fetch(OUT / "finite" / k)
    free, maximum = fetch(OUT / "unlimited" / k)
    for f, holds, ords in [("finite", funded, original), ("unlimited", free, maximum)]:
        assert set(ords) <= set(raw)
        states = {t: reason(t, holds, ords, chosen[anchor[t[1]]]) for t in raw}
        assert "other" not in states.values()
        assert len(ords) == sum(
            v in ("filled", "cash", "dropped", "expired") for v in states.values()
        )
        for t, v in events.items():
            why = states[v["symbol"], v["signal"]]
            assert proof[k, f][t]["reason"] == ("exact" if why == "filled" else why)
        for p in periods:
            for label, mask in [("all", raw), ("repeat", repeat)]:
                c = Counter(states[t] for t in mask if p == "full" or t[1] >= "2022")
                out.append(
                    dict(
                        key=k,
                        fund=f,
                        period=p,
                        group=label,
                        signals=sum(c.values()),
                        **{
                            r: c[r]
                            for r in (
                                "filled",
                                "held",
                                "not_selected",
                                "cash",
                                "dropped",
                                "expired",
                            )
                        },
                    )
                )
        nav = np.array(
            [1e7] + [float(r["equity"]) for r in read(OUT / f / k / "equity_curve.csv")]
        )
        assert len(nav) == 2418
        for p in periods:
            a = days.index("2022-01-04") if p == "2022+" else 0
            x = np.diff(nav[a:]) / nav[a:-1]
            obs = next(
                q
                for q in rows("actual")
                if q["period"] == p and q["fund"] == f and q["key"] == k
            )
            assert np.allclose(
                [float(obs[b]) for b in ("ret", "sharpe", "dd")],
                [
                    100 * (nav[-1] / nav[a] - 1),
                    np.sqrt(252) * x.mean() / x.std(ddof=1),
                    100 * np.min(nav[a:] / np.maximum.accumulate(nav[a:]) - 1),
                ],
            )
    actual = rows("actual_winners")
    wins = {
        (q["symbol"], q["entry"])
        for q in actual
        if q["key"] == k and q["fund"] == "finite"
    }
    free_wins = [q for q in actual if q["key"] == k and q["fund"] == "unlimited"]
    orders = {
        (v["symbol"], v["time"][:10]): sig
        for sig, v in maximum.items()
        if v["status"] == "FILLED"
    }
    for q in free_wins:
        s, d = eq(q)
        t = orders[s, d]
        why = reason(t, funded, original, chosen[anchor[t[1]]])
        assert (why == "filled") == ((s, d) in wins)
        overlap = [(a, b) for a, b in funded[s] if max(a, d) < min(b, q["exit"])]
        diff.append(
            dict(
                key=k,
                symbol=s,
                signal=t[1],
                entry=d,
                exit=q["exit"],
                peak=q["peak_pct"],
                net=q["net_pct"],
                on_pool_date=q["exact"],
                why=why,
                held=int(bool(overlap)),
                later=min((a for a, b in overlap if a > d), default=""),
                delayed50=int(any((s, a) in wins for a, b in overlap if a > d)),
            )
        )
    for p in periods:
        cohort = [
            q for q in diff if q["key"] == k and (p == "full" or q["entry"] >= "2022")
        ]
        c = Counter(q["why"] for q in cohort)
        flat.append(
            dict(
                key=k,
                period=p,
                unlimited=len(cohort),
                common=c["filled"],
                cash=c["cash"],
                held=c["held"],
                later=sum(bool(q["later"]) for q in cohort),
                delayed50=sum(q["delayed50"] for q in cohort),
                never=sum(not q["held"] for q in cohort),
                finite_only=sum(
                    t not in {eq(q) for q in cohort}
                    for t in wins
                    if p == "full" or t[1] >= "2022"
                ),
            )
        )
write("raw_states.csv", out)
write("budget_winners.csv", diff)
write("budget.csv", flat)
report = dict(
    study="cn_select",
    run=ROOT.name,
    asof_candidates=510 * 30,
    raw_signals=len(raw),
    repeats=len(repeat),
    orders=len(order),
    episodes=len(events),
    strategy_event_checks=sum(len(v) for v in proof.values()),
    prior_csv=30,
    control_pairs=100,
    days=len(days),
)
assert all(
    digest(ROOT / k) == v
    for k, v in json.loads((OUT / "inputs.json").read_text()).items()
)
(OUT / "verification.json").write_text(json.dumps(report, indent=2))
print(report)
