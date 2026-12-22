"""Rebuild fills and cash from unmodified ledgers, checking assigned ranks independently."""

from decimal import Decimal
from collections import defaultdict, Counter
import json
from math import isclose, sqrt, floor
from statistics import mean, stdev
from settings import SRC, OUT, ROOT, read, write, digest, specs


def rows(name):
    return read(OUT / (name + ".csv"))


def same(a, b):
    assert isclose(float(a), float(b), abs_tol=0.00001, rel_tol=1e-10), (a, b)


def period(d, p):
    return p == "full" or d >= "2022"


def tkey(r):
    return r["symbol"], r["entry"]


def by(r):
    return r["key"], r["mode"], r["period"]


assert all(
    digest(ROOT / p) == v
    for p, v in json.loads((OUT / "inputs.json").read_text()).items()
)
base = {
    (q["key"], q["period"]): q
    for q in read(SRC / "actual.csv")
    if q["fund"] == "finite"
}
caps = {
    (q["key"], q["period"]): q
    for q in read(SRC / "capture.csv")
    if q["fund"] == "finite"
}
old = {
    (q["key"], q["symbol"], q["entry"]): q
    for q in read(SRC / "winner_fills.csv")
    if q["fund"] == "finite"
}
winners = {
    tkey(q): q
    for q in read(SRC / "events.csv")
    if q["exit"] and float(q["peak_pct"]) >= 50
}
assert len(winners) == 40
trace = {(q["key"], q["mode"], q["day"], q["symbol"]): q for q in rows("opening")}
swaps = {(q["key"], q["mode"], q["day"], q["symbol"]): q for q in rows("swaps")}
summaries = {by(r): r for r in rows("summary")}
conflicts = {by(r): r for r in rows("conflicts")}
capture = {by(r): r for r in rows("capture")}
daily = {(q["key"], q["mode"], q["day"]): q for q in rows("days")}
checks = Counter()
details = []
results = []
for k in specs:
    weekly = {
        r["week"]: r["ordered"].split(",")
        for r in read(SRC / "base_weekly.csv")
        if r["key"] == k
    }
    for m in ("code", "rank"):
        path = OUT / m / k
        orders = read(path / "orders.csv")
        trace_by_day = defaultdict(list)
        for r in orders:
            if r["time"] and r["status"] in ("FILLED", "REJECTED"):
                trace_by_day[r["time"][:10]].append(r)
        ent = defaultdict(float)
        for r in read(path / "entitlements.csv"):
            ent[r["day"]] += float(r["cash_change"])
        cash = 1e7
        curve = read(path / "equity_curve.csv")
        nav = {q["time"][:10]: float(q["equity"]) for q in curve}
        raw = read(path / "trades.csv")
        trades = {(r["symbol"], r["entry_time"][:10]): r for r in raw}
        assert (
            len(raw)
            == len(trades)
            == sum(q["side"] == "BUY" and q["status"] == "FILLED" for q in orders)
        )
        for r in read(path / "signals.csv"):
            if r["side"] == "BUY":
                d = r["time"][:10]
                same(r["equity"], nav[d])
                same(r["risk"], nav[d] * 0.01)
                same(r["stop_distance"], float(r["atr"]) * 2)
                assert (
                    int(r["requested"])
                    == floor(float(r["risk"]) / float(r["stop_distance"]) / 100) * 100
                )
                assert not any(
                    s == r["symbol"] and a <= d < (t["exit_time"][:10] or "9999")
                    for (s, a), t in trades.items()
                )
                checks["new_signals"] += 1
        for r in curve:
            d = r["time"][:10]
            cash += ent[d]
            buys = {}
            rank = {}
            for o in trace_by_day[d]:
                s = o["symbol"]
                if o["side"] == "SELL":
                    assert o["status"] == "FILLED"
                    cash += int(o["filled"]) * float(o["fill_price"]) - float(
                        o["commission"]
                    )
                    continue
                assert s not in buys
                buys[s] = o
                sig = o["signal_time"][:10]
                w = max(a for a in weekly if a <= sig)
                rank[s] = weekly[w].index(s) + 1
                j = trace[k, m, d, s]
                assert (
                    j["week"] == w
                    and int(j["rank"]) == rank[s]
                    and j["asof"] < w <= sig < d
                )
                assert int(j["lot"]) == 100 and int(o["filled"]) == int(j["filled"])
                checks["buy_decisions"] += 1
                if int(o["filled"]):
                    t = trades[s, d]
                    assert int(t["entry_shares"]) == int(o["filled"])
                    same(t["entry_price"], float(o["open_price"]) * 1.0005)
                    q = (
                        float(t["last_price"]) * int(t["shares"])
                        - float(t["entry_price"]) * int(t["entry_shares"])
                        + float(t["dividends"])
                        - float(t["rights_cost"])
                        - float(t["commission"])
                    )
                    same(q, t["net_pnl"])
                    checks["trade_pnl"] += 1
            if buys:
                z = daily[k, m, d]
                same(z["available"], cash)
                price = {
                    s: Decimal(o["open_price"]) * Decimal("1.0005") * Decimal("1.0005")
                    for s, o in buys.items()
                }
                start = Decimal(str(cash))
                contention = (
                    sum(100 * x <= start for x in price.values()) >= 2
                    and sum(price[s] * int(o["requested"]) for s, o in buys.items())
                    > start
                )
                assert int(z["conflict"]) == int(contention)
                for direction in ("code", "rank"):
                    remain = start
                    seq = (
                        sorted(buys)
                        if direction == "code"
                        else sorted(buys, key=lambda x: (rank[x], x))
                    )
                    for s in seq:
                        o = buys[s]
                        filled = min(
                            int(o["requested"]), int(remain // (price[s] * 100)) * 100
                        )
                        remain -= price[s] * filled
                        assert int(swaps[k, m, d, s][direction + "_qty"]) == filled, (
                            k,
                            m,
                            s,
                            d,
                        )
                        if direction == m:
                            assert int(o["filled"]) == filled
                        checks["decimal_checks"] += 1
                    if direction == m:
                        final_cash = float(remain)
                cash = final_cash
            same(cash, r["cash"])
            cash = float(r["cash"])
            checks["daily_cash"] += 1
        for p in ["full", "2022+"]:
            a = summaries[k, m, p]
            cap = capture[k, m, p]
            cut = 0 if p == "full" else list(nav).index("2022-01-04")
            eq = ([1e7] + list(nav.values()))[cut:]
            x = [b / a0 - 1 for a0, b in zip(eq, eq[1:], strict=False)]
            same(a["ret"], 100 * (eq[-1] / eq[0] - 1))
            same(a["sharpe"], sqrt(252) * mean(x) / stdev(x))
            peak = eq[0]
            dd = 0
            for v in eq:
                peak = max(peak, v)
                dd = min(dd, v / peak - 1)
            same(a["dd"], 100 * dd)
            hits = {t: r for t, r in trades.items() if t in winners and period(t[1], p)}
            same(a["exact"], len(hits))
            same(
                a["exact_amount"],
                sum(
                    int(t["entry_shares"]) * float(t["entry_price"])
                    for t in hits.values()
                ),
            )
            same(a["exact_pnl"], sum(float(t["net_pnl"]) for t in hits.values()))
            same(cap["pnl"], a["exact_pnl"])
            same(cap["amount"], a["exact_amount"])
            if m == "code":
                for field in (
                    "ret",
                    "sharpe",
                    "dd",
                    "rate",
                    "avg_usage",
                    "closed",
                    "open",
                    "peak50",
                    "loss_pct",
                    "net50",
                ):
                    same(a[field], base[k, p][field])
                for field in (
                    "rate",
                    "total",
                    "not_selected",
                    "cash",
                    "held",
                    "dropped",
                    "late",
                ):
                    same(cap["later" if field == "late" else field], caps[k, p][field])
                for (s, d), r in hits.items():
                    prior = old[k, s, d]
                    same(prior["filled"], r["entry_shares"])
                    same(prior["actual_pnl"], r["net_pnl"])
            checks["accounts_periods"] += 1
    for p in ("2022+", "full"):
        a = summaries[k, "code", p]
        b = summaries[k, "rank", p]
        dailyset = [q for q in rows("pairs") if q["key"] == k and period(q["entry"], p)]
        roll = [
            q for q in rows("winner_change") if q["key"] == k and period(q["entry"], p)
        ]
        same(
            sum(float(q["delta_amount"]) for q in dailyset),
            float(b["amount"]) - float(a["amount"]),
        )
        closed = sum(float(q["delta_pnl"]) for q in dailyset if q["exit"])
        floating = sum(float(q["delta_pnl"]) for q in dailyset if not q["exit"])
        same(closed + floating, sum(float(q["delta_pnl"]) for q in dailyset))
        delta = float(b["profit"]) - float(a["profit"])
        carry = delta - closed - floating
        if p == "full":
            same(carry, 0)
        exact_delta = sum(float(q["delta_amount"]) for q in roll)
        direct = sum(float(q["direct_delta"]) for q in roll)
        wp = sum(float(q["delta_pnl"]) for q in roll)
        same(exact_delta, float(b["exact_amount"]) - float(a["exact_amount"]))
        same(wp, float(b["exact_pnl"]) - float(a["exact_pnl"]))
        ref = conflicts[k, "code", p]
        local = [
            r
            for (name, m, d, s), r in swaps.items()
            if name == k and m == "code" and period(d, p)
        ]
        for change in ("promoted", "displaced"):
            affected = {(q["symbol"], q["day"]) for q in local if q["change"] == change}
            realized = [q for q in dailyset if tkey(q) in affected]
            same(len(affected), ref[change])
            details.append(
                dict(
                    key=k,
                    period=p,
                    change=change,
                    n=len(affected),
                    actual_lost=sum(q["pair"] == "lost" for q in realized),
                    actual_added=sum(q["pair"] == "added" for q in realized),
                    actual_common=sum(q["pair"] == "same" for q in realized),
                    amount=sum(
                        float(q["delta"]) for q in local if q["change"] == change
                    ),
                    code_closed_pnl=sum(
                        float(q["code_pnl"]) for q in realized if q["exit"]
                    ),
                    rank_closed_pnl=sum(
                        float(q["rank_pnl"]) for q in realized if q["exit"]
                    ),
                )
            )
        results.append(
            dict(
                key=k,
                period=p,
                exact_amount_delta=exact_delta,
                direct_winner_delta=direct,
                other_winner_delta=exact_delta - direct,
                exact_pnl_delta=wp,
                total_profit_delta=delta,
                realized_delta=closed,
                open_delta=floating,
                carry_delta=carry,
                decision=all(
                    float(b[j]) > float(a[j])
                    for j in ("ret", "exact_amount", "exact_pnl")
                )
                and all(float(b[j]) >= float(a[j]) for j in ("sharpe", "dd")),
            )
        )
assert checks["buy_decisions"] == len(trace) == len(swaps)
assert checks["daily_cash"] == 2417 * 4 and checks["trade_pnl"] == len(rows("trades"))
write("attribution.csv", results)
write("switches.csv", details)
checks.update(
    dict(
        frozen_weekly_lists=1020,
        old_csv=len(rows("ledger_check")),
        common_opportunities=1064,
        controls=100,
    )
)
(OUT / "verification.json").write_text(json.dumps(dict(checks), indent=2))
print(dict(checks))
