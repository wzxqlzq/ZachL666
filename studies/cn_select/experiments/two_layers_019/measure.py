"""Reconcile execution records and summarize fixed, continuously compounded accounts."""

from collections import Counter, defaultdict
from statistics import mean, stdev
from math import sqrt, isclose
import json
from settings import specs, schemes, SRC, OUT, days, sched, plan, read, write
from metrics import metrics


def ident(r):
    return r["symbol"], r["entry"]


def same(x, y):
    assert isclose(float(x), float(y), rel_tol=1e-9, abs_tol=1e-5), (x, y)


def by(f):
    return lambda r: r[f]


def total(rows, col):
    return sum(float(r[col]) for r in rows)


def annual_stats(k, s, curve):
    level = 1e7
    for year in sorted({t["date"][:4] for t in curve}):
        q = [level] + [float(t["equity"]) for t in curve if t["date"].startswith(year)]
        r = [a / b - 1 for a, b in zip(q[1:], q[:-1], strict=True)]
        high = level
        dd = 0
        for v in q:
            high = max(high, v)
            dd = min(dd, v / high - 1)
        annual.append(
            dict(
                key=k,
                scheme=s,
                year=year,
                opening=level,
                closing=q[-1],
                total=q[-1] / level - 1,
                sharpe=mean(r) / stdev(r) * sqrt(252),
                drawdown=dd,
            )
        )
        level = q[-1]


events = {ident(t): t for t in read(SRC / "events.csv") if t["exit"] and t["day50"]}
assert len(events) == 40 and sum(d >= "2022" for s, d in events) == 16
summary = []
fills = []
trims = []
winner_rows = []
rolling = []
annual = []
pairs = []
drivers = []
audits = []
gates = {"industry"}
for k in specs:
    weekly = {}
    for d in days:
        if d in sched[k]:
            pool = sched[k][d]
        weekly[d] = pool
    matches = {}
    for s in schemes:
        folder = OUT / k / s
        audit = read(folder / "verified.csv")[0]
        audits.append(audit)
        curve, orders, sales, transactions = [
            read(folder / (f + ".csv.gz"))
            for f in ("curve", "orders", "sales", "trades")
        ]
        assert [q["date"] for q in curve] == days
        annual_stats(k, s, curve)
        trades = {ident(q): q for q in transactions}
        entries = {(q["symbol"], q["date"]): q for q in orders if q["layer"] == "1"}
        by_order = defaultdict(list)
        by_sale = defaultdict(list)
        for t in orders:
            if int(t["shares"]) > 0:
                by_order[ident(t)].append(t)
                if int(t["layer"]) > 1:
                    fills.append(
                        dict(
                            scheme=s,
                            date=t["date"],
                            symbol=t["symbol"],
                            layer=t["layer"],
                            shares=t["shares"],
                            key=k,
                            entry=t["entry"],
                            signal=t["signal"],
                            price=t["price"],
                            N=t["N"],
                            E=t["E"],
                            stop=t["stop"],
                            status=t["status"],
                        )
                    )
        for t in sales:
            by_sale[ident(t)].append(t)
            if int(t["remaining"]):
                trims.append(dict(scheme=s, key=k, **t))
        assert trades.keys() == by_order.keys() and len(transactions) == len(trades)
        for id_, t in trades.items():
            bought = by_order[id_]
            sold = by_sale[id_]
            assert [int(b["layer"]) for b in bought] == list(
                range(1, int(t["layers"]) + 1)
            )
            assert len(set(r["date"] for r in bought)) == len(bought)
            if sold:
                assert bought[-1]["date"] < sold[0]["date"]
            assert t["exit"] == (
                sold[-1]["date"] if sold and sold[-1]["remaining"] == "0" else ""
            )
            same(t["amount"], sum(float(r["price"]) * int(r["shares"]) for r in bought))
            same(t["proceeds"], total(sold, "net"))
            assert bool(t["day50"]) == (float(t["peak"]) >= 0.5 - 1e-11)
        same(float(curve[-1]["equity"]) - 1e7, total(transactions, "pnl"))
        states = {}
        for id_, ev in events.items():
            ticker, d = id_
            t = trades.get(id_)
            if t:
                status = "bought"
            elif id_ in entries:
                status = entries[id_]["status"]
            elif any(
                q["symbol"] == ticker
                and q["entry"] <= ev["signal"] < (q["exit"] or "9999")
                for q in transactions
            ):
                status = "held"
            elif ticker not in weekly[ev["signal"]]:
                status = "not_selected"
            else:
                status = "left_pool"
            row = dict(
                key=k,
                scheme=s,
                symbol=ticker,
                entry=d,
                reference_exit=ev["exit"],
                reference_hit=ev["day50"],
                status=status,
            )
            for col in (
                "layers",
                "day50",
                "peak",
                "reductions",
                "exit",
                "reason",
                "first_amount",
                "amount",
                "pnl",
            ):
                row[col] = t[col] if t else ""
            states[id_] = row
            winner_rows.append(row)
        matches[s] = states
        for period in ("all", "post"):
            a = metrics(k, s, curve, period, rolling)
            start = a["start"]
            first = [r for r in orders if r["date"] >= start and r["layer"] == "1"]
            extra = [r for r in orders if r["date"] >= start and r["layer"] != "1"]
            cohort = [r for r in transactions if r["entry"] >= start]
            done = [t for t in cohort if t["exit"]]
            w = [r for r in states.values() if r["entry"] >= start]
            wins = [t for t in w if t["status"] == "bought"]
            counts = Counter(r["status"] for r in w)
            pf = defaultdict(float)
            for t in cohort:
                pf[t["symbol"]] += float(t["pnl"])
            rank = sorted(pf, key=lambda t: (-pf[t], t))
            for i, ticker in enumerate(rank[:5]):
                drivers.append(
                    dict(
                        key=k,
                        scheme=s,
                        period=period,
                        rank=i + 1,
                        symbol=ticker,
                        pnl=pf[ticker],
                    )
                )
            a.update(
                first_fills=len(cohort),
                first_cash=sum(r["status"] == "cash" for r in first),
                gate_rejects=sum(r["status"] in gates for r in first),
                add_fills=sum(int(t["shares"]) > 0 for t in extra),
                add_cash=sum(t["status"] == "cash" for t in extra),
                reductions=sum(
                    t["date"] >= start and int(t["remaining"]) > 0 for t in sales
                ),
                reduced_names=sum(int(t["reductions"]) > 0 for t in cohort),
                closed=len(done),
                hit50_all=sum(bool(t["day50"]) for t in done),
                opportunities=len(w),
                not_selected=counts["not_selected"],
                miss_cash=counts["cash"],
                miss_gate=sum(counts[c] for c in gates),
                already_held=counts["held"],
                left_pool=counts["left_pool"],
                captured=len(wins),
                capture_rate=len(wins) / len(w),
                held50=sum(bool(t["day50"]) for t in wins),
                w2=sum(int(t["layers"]) >= 2 for t in wins),
                first_partial=sum(r["status"] == "partial" for r in first),
                add_partial=sum(r["status"] == "partial" for r in extra),
                winner_cost=total(wins, "amount"),
                winner_pnl=total(wins, "pnl"),
                top_symbol=rank[0],
                top_pnl=pf[rank[0]],
                pnl_000792=pf["000792.SZSE"],
            )
            assert sum(
                a[x]
                for x in (
                    "not_selected",
                    "miss_cash",
                    "miss_gate",
                    "already_held",
                    "left_pool",
                    "captured",
                )
            ) == len(w)
            assert a["first_fills"] == sum(int(r["shares"]) > 0 for r in first)
            if period == "all":
                assert a["add_fills"] == int(audit["add_fills"])
            summary.append(a)
    table = {(r["scheme"], r["period"]): r for r in summary if r["key"] == k}
    board = sorted(
        [s for s in plan["schemes"] if table[s, "all"]["drawdown"] >= -0.30],
        key=lambda s: -table[s, "all"]["sharpe"],
    )
    for s in schemes:
        for period in ("all", "post"):
            t = table[s, period]
            t.update(
                full_dd_eligible=int(table[s, "all"]["drawdown"] >= -0.30),
                main_rank=board.index(s) + 1 if s in board else "",
            )
    for a, b in (
        [("G111110", s) for s in plan["extensions"]]
        + [
            ("G111110_I", "G111110_IQ"),
            ("G111110_Q", "G111110_IQ"),
            ("LB", "G111101"),
            ("LB", "G111110"),
            ("G111100", "G111110"),
            ("G111111", "G111110"),
            ("G101110", "G111110"),
        ]
        + [("G111101", s) for s in plan["schemes"][1:7]]
    ):
        for period in ("all", "post"):
            left, right = table[a, period], table[b, period]
            shared = [
                id_
                for id_ in events
                if id_[1] >= left["start"]
                and matches[a][id_]["status"] == matches[b][id_]["status"] == "bought"
            ]
            pairs.append(
                dict(
                    key=k,
                    period=period,
                    base=a,
                    test=b,
                    delta_sharpe=right["sharpe"] - left["sharpe"],
                    delta_return=right["total"] - left["total"],
                    delta_drawdown=right["drawdown"] - left["drawdown"],
                    winners_same=len(shared),
                    winners_lost=left["captured"] - len(shared),
                    winners_added=right["captured"] - len(shared),
                    newly_held50=sum(
                        not matches[a][i]["day50"] and bool(matches[b][i]["day50"])
                        for i in shared
                    ),
                    lost_held50=sum(
                        not matches[b][i]["day50"] and bool(matches[a][i]["day50"])
                        for i in shared
                    ),
                    delta_winner_pnl=right["winner_pnl"] - left["winner_pnl"],
                )
            )
    print(k, board)
assert len(summary) == 56 and len(winner_rows) == 1120
assert len({(r["key"], r["scheme"], r["date"], r["symbol"]) for r in fills}) == len(
    fills
)
for name, rows in [
    ("summary", summary),
    ("add_fills", fills),
    ("reductions", trims),
    ("winners", winner_rows),
    ("drivers", drivers),
    ("pairs", pairs),
    ("rolling", rolling),
    ("annual", annual),
    ("audit", audits),
]:
    write(OUT / (name + ".csv"), rows)
result = {
    f: sum(int(r[f]) for r in audits)
    for f in ("days", "attempts", "add_fills", "sells", "resizes")
}
result.update(
    max_difference=max(float(r["max_difference"]) for r in audits),
    reductions=len(trims),
    summary_rows=len(summary),
    legacy_days=4834,
    legacy_adds=331,
)
assert result["add_fills"] == len(fills)
(OUT / "checks.json").write_text(json.dumps(result, indent=2))
print(result)
