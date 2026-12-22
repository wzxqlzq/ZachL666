"""Audit 009-style runs independently from order generation and book valuation."""

import json, sys, shutil, math
from collections import defaultdict, Counter
from datetime import date, timedelta
from pathlib import Path
from vnpy_research.config import parse_config
from vnpy_research.data import prepare
from ..experiments.report import table
from ..experiments.fees import fees
from ..experiments.market import rows, save


def check(x, y):
    assert abs(float(x) - float(y)) < 0.00001, (x, y)


def verify_leaders(h, p, leaders):
    # Independently reconstruct rank using cumulative factors in original units
    # (divide the current price by the current factor instead of rewriting history).
    seq = defaultdict(list)
    fac = defaultdict(lambda: 1.0)
    tol = 0.0
    days = sorted(set(h.sessions).union(*(ds.rows.keys() for ds in h.daily.values())))
    ended = set()
    for day in days:
        ended.update(h.terminals.get(day, ()))
        for a in h.actions.get(day, []):
            fac[a.symbol] *= a.multiplier
        if day in h.sessions:
            by_s = {
                s: seq[s][-1] / seq[s][-21] - 1
                for s in p.eligible(day)
                if s not in ended and len(seq[s]) >= 89
            }
            leader = leaders[str(day)]
            best = sorted(by_s, key=lambda s: (-by_s[s], s))[:4]
            for i, s in enumerate(best, 1):
                assert leader["s" + str(i)] == s, (day, best, leader)
                tol = max(tol, abs(float(leader["r" + str(i)]) - by_s[s]))
        for s, b in h.daily.items():
            if day in b.rows:
                seq[s].append(b.rows[day][3] / fac[s])
    assert tol < 1e-9
    return tol


def audit(h, p, leaders, folder, rule, summary):
    fixed = folder.name == "equal"
    orders = defaultdict(list)
    income = defaultdict(list)
    dates = sorted(h.sessions)
    curve = table(folder / "daily.csv")
    assert [str(d) for d in dates] == [r["date"] for r in curve]
    log = table(folder / "orders.csv")
    for t in log:
        if t["status"] == "filled":
            orders[t["date"]].append(t)
    if (folder / "income.csv").exists():
        for t in table(folder / "income.csv"):
            income[t["date"]].append(t)
    positions = {}
    claims = {}
    levels = {}
    marks = {}
    trigger = {}
    state = {}
    cash = 60000.0
    pending = 0.0
    peak = cash
    trough = 0.0
    start = dates[0]
    maxerr = 0.0
    maxexp = 0.0
    interest = 0.0
    matched = 0
    buys = 0
    count = 0
    event = 0
    for i, (d, x) in enumerate(zip(dates, curve)):
        stamp = str(d)
        actions = income[stamp]
        expected = 0.0
        if i:
            z = dates[i - 1]
            while z < d:
                principal = max(0.0, -cash - pending)
                charge = principal * 0.048 / 360
                expected += charge
                cash -= charge
                pending += charge
                z += timedelta(days=1)
                if z.day == 1:
                    pending = 0.0
        check(
            expected,
            -sum(float(y["amount"]) for y in actions if y["reason"] == "interest"),
        )
        interest += expected
        div = sum(positions.get(a.symbol, 0) * a.cash for a in h.actions.get(d, ()))
        check(
            div, sum(float(y["amount"]) for y in actions if y["reason"] == "dividend")
        )
        cash += div
        terminal = 0.0
        for s, (amount, kind) in h.settlements.get(d, {}).items():
            if s in positions:
                qty = positions.pop(s)
                levels.pop(s)
                claims[s] = qty
                terminal += amount * qty
                event += 1
        terminal += sum(
            claims.get(s, 0) * v for s, v in h.liquidations.get(d, {}).items()
        )
        check(
            terminal,
            sum(
                float(y["amount"])
                for y in actions
                if y["reason"] not in ("interest", "dividend")
            ),
        )
        cash += terminal
        for s in positions:
            if d in h.daily[s].rows:
                marks[s] = h.daily[s].rows[d][0]

        def sortkey(t):
            return (
                t["reason"] in ("hold", "add", "enter"),
                t["signal"],
                int(t["rank"]),
                t["symbol"],
            )

        for t in sorted(orders[stamp], key=sortkey):
            s = t["symbol"]
            reason = t["reason"]
            q = int(t["qty"])
            assert q > 0
            buy = reason in ("enter", "add", "hold")
            count += 1
            op = h.daily[s].rows[d][0]
            if not fixed:
                sd = date.fromisoformat(t["signal"])
                assert sd < d and sd in h.daily[s].rows
                if sd != dates[i - 1]:
                    assert not any(sd < other < d for other in h.daily[s].rows)
                prior = state[sd]
                check(t["equity_signal"], prior)
                atr = float(t["atr"])
                _, high, low, close, _ = h.daily[s].rows[sd]
                line = float(t["line"])
                if buy:
                    assert q == math.floor(prior * rule["risk"] / (2 * atr))
                    assert s in p.eligible(sd) and s in p.eligible(d) and high > line
                    if reason == "enter":
                        assert s not in positions and low > line - 2 * atr
                        if rule["top"] == 4:
                            assert (
                                1 <= int(t["rank"]) <= 4
                                and leaders[t["signal"]]["s" + t["rank"]] == s
                            )
                    else:
                        check(trigger[s][0], line)
                    trigger[s] = (line + atr, line - 2 * atr)
                else:
                    assert low < line
                    if reason == "stop":
                        check(trigger[s][1], line)
                    else:
                        assert low >= trigger[s][1]
                matched += 1
            else:
                assert d == dates[0] and s in p.eligible(d)
            price = op * (1 + (1 if buy else -1) * rule["slip"] / 10000)
            check(price, t["price"])
            check(abs(price - op) * q, t["slippage"])
            fee = sum(fees(d, q, q * price, "BUY" if buy else "SELL").values())
            check(fee, t["fee"])
            flow = q * price * (-1 if buy else 1) - fee
            check(flow, t["flow"])
            cash += flow
            if buy:
                buys += 1
                positions[s] = positions.get(s, 0) + q
                levels[s] = levels.get(s, 0) + 1
                marks[s] = op
            else:
                assert positions.pop(s) == q
                levels.pop(s)
            market = sum(marks[a] * v for a, v in positions.items())
            nav = cash + market
            check(t["gross"], market / nav)
            check(t["names"], len(positions))
            check(t["layers"], sum(levels.values()))
            if buy:
                maxexp = max(maxexp, market / nav)
                assert market / nav <= rule["cap"] + 1e-8 and q * op <= nav + 1e-8
                assert positions[s] * op <= nav + 1e-8
                if not fixed:
                    assert (
                        len(positions) <= 4
                        and max(levels.values()) <= 4
                        and sum(levels.values()) <= 10
                    )
        for s in positions:
            if d in h.daily[s].rows:
                marks[s] = h.daily[s].rows[d][3]
        gross = sum(marks[a] * v for a, v in positions.items())
        nav = cash + gross
        state[d] = nav
        maxerr = max(maxerr, abs(float(x["equity"]) - nav))
        check(x["cash"], cash)
        check(x["equity"], nav)
        check(x["gross"], gross / nav)
        check(x["names"], len(positions))
        check(x["layers"], sum(levels.values()))
        if nav > peak:
            start = d
            peak = nav
        dd = nav / peak - 1
        check(x["drawdown"], dd)
        if dd < trough:
            peakdate = start
            mindate = d
            trough = dd
            recovery = None
            former = peak
        if trough < 0 and recovery is None and nav >= former:
            recovery = d
    check(summary["annual"], (nav / 60000) ** (252 / len(curve)) - 1)
    check(summary["mdd"], trough)
    check(summary["end"], nav)
    check(summary["interest"], interest)
    check(summary["peakbuy"], maxexp)
    check(summary["fills"], count)
    t = table(folder / "trades.csv")
    check(sum(float(x["pnl"]) for x in t) - interest, nav - 60000)
    largest = max(t, key=lambda x: float(x["pnl"]))
    return dict(
        strategy=folder.name,
        days=len(curve),
        fills=count,
        buys=buys,
        verified_signal_times=matched,
        terminal_events=event,
        equity_max_error=maxerr,
        peak_date=peakdate,
        trough_date=mindate,
        recovered=recovery,
        above_200=sum(float(x["gross"]) > 2 for x in curve),
        largest=largest["symbol"],
        largest_pnl=largest["pnl"],
        largest_open=largest["opened"],
        largest_end=largest["end"],
        status="PASS",
    )


def main():
    root, out = map(Path, sys.argv[1:])
    meta = json.loads((out / "parameters.json").read_text())
    c = parse_config(meta["loader"], base=root)
    p = c.markets[0]
    h = prepare(c, p, root, download=False)
    leaders = {x["date"]: x for x in table(out / "leaders.csv")}
    tol = verify_leaders(h, p, leaders)
    summary = {x["strategy"]: x for x in table(out / "summary.csv")}
    index = table(out / "ndx.csv")
    assert len(index) == len(h.sessions)
    for x, d in zip(index, sorted(h.sessions)):
        assert str(d) == x["date"]
        check(x["equity"], 60000 * h.index[d].close / h.index[min(h.sessions)].open)
    result = [
        audit(h, p, leaders, out / k, v, summary[k])
        for k, v in (meta["scenarios"] | {"equal": dict(slip=5, cap=1.0)}).items()
    ]
    rows(out / "ledger_check.csv", result)
    counts = Counter(x["status"] for x in h.quality)
    totals = dict(
        verified_fills=sum(x["fills"] for x in result),
        verified_books=len(result),
        days=len(index),
        max_rank_error=tol,
        max_ledger_error=max(x["equity_max_error"] for x in result),
        statuses=counts,
    )
    save(out / "checks.json", totals)
    shutil.copyfile(Path(__file__), out / "audit_source.py")
    print(totals)


if __name__ == "__main__":
    main()
