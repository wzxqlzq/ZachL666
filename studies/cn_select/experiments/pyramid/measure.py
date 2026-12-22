"""Read-only evaluation using frozen opportunity identities and actual first fills."""

from statistics import mean
from collections import Counter, defaultdict
from math import isclose
import json
import numpy as np
from settings import specs, read, write, OUT, SRC, ROOT, digest, plan, DATA
from trade_review import dates, detail


def data(n):
    return read(OUT / (n + ".csv"))


def ident(q):
    return q["symbol"], q["entry"]


def active(d, p):
    return p == "full" or d >= "2022"


def total(z, col):
    return sum(r[col] for r in z)


def pct(a, b):
    return 100 * a / b if b else ""


def sharpe(x):
    return np.sqrt(252) * np.mean(x) / np.std(x, ddof=1)


def same(a, b):
    assert isclose(float(a), float(b), rel_tol=1e-9, abs_tol=0.0001), (a, b)


def depth(rows):
    return {f"l{n}": sum(r["levels"] >= n for r in rows) for n in (1, 2, 3, 4)}


def layer_metrics(z):
    return dict(
        **depth(z),
        first_amount=total(z, "first_amount"),
        add_amount=total(z, "add_amount"),
        amount=total(z, "amount"),
        pnl=total(z, "pnl"),
        add_pnl=total(z, "add_pnl"),
        actual50=sum(bool(q["day50"]) for q in z),
        losses=sum(q["pnl"] < 0 for q in z),
    )


periods = ["2022+", "full"]
arms = list(plan["groups"])
assert all(
    digest(ROOT / p) == h
    for p, h in json.loads((OUT / "inputs.json").read_text()).items()
)
prior = {
    (r["key"], r["period"]): r
    for r in read(SRC / "summary012.csv")
    if r["mode"] == "code"
}
events = read(SRC / "events.csv")
wins = {ident(q): q for q in events if q["exit"] and q["day50"]}
assert len(wins) == 40 and sum(d >= "2022" for s, d in wins) == 16
attempts = data("add_orders")
opps = data("eligibility")
first = data("first")
audit = {
    (q["key"], q["arm"], q["symbol"], q["entry"]): q for q in data("independent_trades")
}
stats = {(q["key"], q["arm"], q["period"]): q for q in data("independent")}
acts = defaultdict(list)
for q in read(DATA / "cn_actions.csv"):
    acts[q["symbol"]].append(q["ex"])
alltrades = []
details = []
winaudit = []
accounts = []
roll = []
common = []
press = []
stages = []
pairs = []
switch = []
layerfills = []
book = {}
maps = {}
labels = {}
for k in specs:
    sched = {
        r["effective"]: set(r["symbols"].split(","))
        for r in read(SRC / f"schedules/{k}.csv")
    }
    pool = {}
    for d in dates:
        if d in sched:
            last = sched[d]
        pool[d] = last
    att = defaultdict(list)
    elig = defaultdict(list)
    for r in attempts:
        if r["key"] == k:
            att[ident(r)].append(r)
    for r in opps:
        if r["key"] == k:
            elig[ident(r)].append(r)
    for arm in arms:
        folder = OUT / arm / k
        orders = {
            (r["symbol"], r["signal_time"][:10]): r
            for r in read(folder / "orders.csv")
            if r["side"] == "BUY"
        }
        maps[k, arm] = orders
        fills = {
            (q["symbol"], q["day"]): q
            for q in first
            if q["key"] == k and q["arm"] == arm and int(q["filled"])
        }
        trades = {}
        for trade in read(folder / "trades.csv"):
            s, d = trade["symbol"], trade["entry_time"][:10]
            f = fills[s, d]
            q = detail(dict(trade, entry_price=f["price"]))
            term = q["exit"] or "9999"
            ex = min((a for a in acts[s] if d < a <= term), default="")
            adds = att[s, d] if arm == "C" else []
            done = [r for r in adds if int(r["filled"])]
            opts = elig[s, d] if arm == "C" else []
            first_amt = float(f["price"]) * int(f["filled"])
            add_amt = sum(float(v["amount"]) for v in done)
            extra = sum(int(v["filled"]) for v in done)
            units = extra + int(f["filled"])
            assert units == int(trade["entry_shares"])
            same(units * float(trade["entry_price"]), first_amt + add_amt)
            levels = 1 + len(done)
            assert [int(t["level"]) for t in done] == list(range(2, levels + 1))
            proceeds = (q["pnl"] + (first_amt + add_amt) * 1.0005) / units
            add_profit = proceeds * extra - 1.0005 * add_amt
            leave = min(
                (x for x in dates if d < x < term and s not in pool[x]), default=""
            )
            cohort = (s, d) in wins
            q.update(
                first_signal=f["signal"],
                first_price=float(f["price"]),
                n=float(f["n"]),
                cap=int(f["requested"]),
                first_qty=int(f["filled"]),
                first_partial=int(f["reason"] == "cash_limited"),
                levels=levels,
                added_qty=extra,
                first_amount=first_amt,
                add_amount=add_amt,
                amount=first_amt + add_amt,
                add_pnl=add_profit,
                winner=int(cohort),
                ex=ex,
                leave=leave,
                attempts=len(adds),
                cash=sum(r["reason"] == "cash" for r in adds),
                left_close=sum(r["reason"] == "left_pool" for r in opts),
                left_open=sum(r["reason"] == "left_pool" for r in adds),
                ex_close=sum(r["reason"] == "ex" for r in opts),
                ex_open=sum(r["reason"] == "ex" for r in adds),
            )
            proof = audit[k, arm, s, d]
            same(proof["peak"], q["peak_pct"])
            same(proof["pnl"], q["pnl"])
            assert int(proof["levels"]) == levels
            trades[s, d] = q
            alltrades.append(dict(key=k, arm=arm, **q))
            if arm != "C":
                continue
            for r in done:
                layerfills.append(
                    dict(
                        **r,
                        winner=int(cohort),
                        exit=q["exit"],
                        exit_reason=q["reason"],
                        position_pnl=q["pnl"],
                        layer_pnl=proceeds * int(r["filled"])
                        - float(r["amount"]) * 1.0005,
                        actual50=int(bool(q["day50"])),
                    )
                )
            for level in (2, 3, 4):
                if levels < level - 1:
                    break
                rows = [r for r in adds if int(r["level"]) == level]
                valid = [r for r in opts if int(r["level"]) == level]
                success = next((r for r in rows if int(r["filled"])), None)
                o = Counter(r["reason"] for r in rows)
                b = Counter(r["reason"] for r in valid)
                cash = [r for r in rows if r["reason"] == "cash"]
                state = dict(
                    key=k,
                    symbol=s,
                    entry=d,
                    exit=q["exit"],
                    winner=int(cohort),
                    actual50=int(bool(q["day50"])),
                    level=level,
                    reached=int(bool(success)),
                    fill_day=success["day"] if success else "",
                    full=o["full"],
                    partial=o["partial"],
                    trigger_days=len(valid),
                    left_close=b["left_pool"],
                    ex_close=b["ex"],
                    attempts=len(rows),
                    left_open=o["left_pool"],
                    ex_open=o["ex"],
                    cash=o["cash"],
                    below=o["below_last"],
                    no_quote=o["no_quote"],
                    expired=o["expired"],
                    pre_short=sum(int(t["if_first"]) == 0 for t in cash),
                    new_crowd=sum(
                        int(t["if_first"]) > 0 and int(t["if_first_add"]) == 0
                        for t in cash
                    ),
                    earlier_add=sum(int(t["if_first_add"]) > 0 for t in cash),
                    amount=sum(float(t["amount"]) for t in rows),
                )
                assert state["pre_short"] + state["new_crowd"] + state[
                    "earlier_add"
                ] == len(cash)
                details.append(state)
        book[k, arm] = trades
        assert len(trades) == len(fills)

        def why(s, d, sig, trades=trades, orders=orders, pool=pool, k=k, arm=arm):
            if (s, d) in trades:
                return "partial" if trades[s, d]["first_partial"] else "full"
            if any(
                t == s and x <= sig < (u["exit"] or "9999")
                for (t, x), u in trades.items()
            ):
                return "held"
            if s not in pool[sig]:
                return "not_selected"
            order = orders.get((s, sig))
            assert order and order["reason"] in ("insufficient_cash", "left_pool"), (
                k,
                arm,
                s,
                d,
                sig,
                order,
            )
            return "cash" if order["reason"] == "insufficient_cash" else "left_pool"

        labels[k, arm] = why
        for (s, d), v in wins.items():
            match = trades.get((s, d))
            item = dict(
                key=k,
                arm=arm,
                symbol=s,
                entry=d,
                ref_exit=v["exit"],
                ref_day50=v["day50"],
                ref_peak=v["peak_pct"],
                status=why(s, d, v["signal"]),
                later=min(
                    (x for t, x in trades if t == s and d < x < v["exit"]), default=""
                ),
            )
            for n in "levels first_qty cap first_amount add_amount amount pnl add_pnl exit reason day50 peak_pct leave ex attempts cash left_close left_open ex_close ex_open".split():
                item[n] = match[n] if match else ""
            winaudit.append(item)
        curve = read(folder / "equity_curve.csv")
        assert dates == [r["time"][:10] for r in curve]
        nav = np.array([1e7] + [float(r["equity"]) for r in curve])
        ret = np.diff(nav) / nav[:-1]
        for p in periods:
            tag = dict(key=k, arm=arm, period=p)
            start = 0 if p == "full" else dates.index("2022-01-04")
            vals = nav[start:]
            sh = []
            for j, d in enumerate(dates, 1):
                if j - start >= 756 and (j == len(dates) or d[:7] != dates[j][:7]):
                    val = sharpe(ret[j - 756 : j])
                    sh.append(val)
                    roll.append(dict(**tag, end=d, sharpe=val))
            z = [v for (s, d), v in trades.items() if active(d, p)]
            closed = [v for v in z if v["exit"]]
            actual = [r for r in closed if r["day50"]]
            targets = [r for r in z if r["winner"]]
            assert all(r["exit"] for r in targets)
            chosen = [
                r
                for r in winaudit
                if r["key"] == k and r["arm"] == arm and active(r["entry"], p)
            ]
            counts = Counter(r["status"] for r in chosen)
            assert len(targets) == counts["full"] + counts["partial"]
            common.append(
                dict(
                    **tag,
                    denom=len(chosen),
                    selected=len(chosen) - counts["not_selected"],
                    not_selected=counts["not_selected"],
                    held=counts["held"],
                    cash=counts["cash"],
                    left_pool=counts["left_pool"],
                    partial=counts["partial"],
                    rate=pct(len(targets), len(chosen)),
                    **layer_metrics(targets),
                )
            )
            a = dict(
                **tag,
                initial=vals[0],
                final=vals[-1],
                profit=vals[-1] - vals[0],
                ret=100 * (vals[-1] / vals[0] - 1),
                sharpe=sharpe(ret[start:]),
                dd=100 * (vals / np.maximum.accumulate(vals) - 1).min(),
                hits=sum(x > 1 for x in sh),
                windows=len(sh),
                usage=mean(float(r["usage_pct"]) for r in curve[start:]),
                **depth(z),
                closed=len(closed),
                open=len(z) - len(closed),
                mean_net=mean(r["net_pct"] for r in closed),
                loss_pct=pct(sum(r["pnl"] < 0 for r in closed), len(closed)),
                closed_pnl=total(closed, "pnl"),
                peak50=len(actual),
                peak50_l2=sum(r["levels"] >= 2 for r in actual),
                peak50_l3=sum(r["levels"] >= 3 for r in actual),
                peak50_l4=sum(r["levels"] == 4 for r in actual),
                peak50_amount=total(actual, "amount"),
                peak50_pnl=total(actual, "pnl"),
                **{n: total(z, n) for n in ["first_amount", "add_amount", "amount"]},
                add_realized=total(closed, "add_pnl"),
                first_reject=sum(
                    r["reason"] == "insufficient_cash" and active(r["time"], p)
                    for r in orders.values()
                ),
            )
            for n in ("initial", "final", "sharpe", "dd", "ret"):
                same(a[n], stats[k, arm, p][n])
            if arm == "A":
                for n in (
                    "initial",
                    "final",
                    "sharpe",
                    "dd",
                    "ret",
                    "peak50",
                    "closed",
                    "amount",
                ):
                    same(a[n], prior[k, p][n])
                same(common[-1]["pnl"], prior[k, p]["exact_pnl"])
                same(common[-1]["amount"], prior[k, p]["exact_amount"])
            accounts.append(a)
    for t in sorted(set(book[k, "C0"]) | set(book[k, "C"]), key=lambda v: (v[1], v[0])):
        a, b = book[k, "C0"].get(t), book[k, "C"].get(t)
        s, d = t
        f = a or b
        row = dict(
            key=k,
            symbol=s,
            entry=d,
            winner=f["winner"],
            group="same" if a and b else ("added" if b else "lost"),
            C0_reason=labels[k, "C0"](s, d, f["first_signal"]),
            C_reason=labels[k, "C"](s, d, f["first_signal"]),
        )
        for j, x in (("C0", a), ("C", b)):
            for n in (
                "first_qty",
                "first_amount",
                "exit",
                "reason",
                "pnl",
                "levels",
                "day50",
            ):
                row[j + "_" + ("exit_reason" if n == "reason" else n)] = (
                    x[n] if x else ""
                )
        pairs.append(row)
    for p in periods:
        tag = dict(key=k, period=p)
        z = [r for r in pairs if r["key"] == k and active(r["entry"], p)]
        lost = [r for r in z if r["group"] == "lost"]
        added = [r for r in z if r["group"] == "added"]
        switch.append(
            dict(
                **tag,
                same=sum(r["group"] == "same" for r in z),
                lost=len(lost),
                added=len(added),
                cash_lost=sum(r["C_reason"] == "cash" for r in lost),
                held_lost=sum(r["C_reason"] == "held" for r in lost),
                cash_added=sum(r["C0_reason"] == "cash" for r in added),
                winner_lost=sum(r["winner"] for r in lost),
                winner_added=sum(r["winner"] for r in added),
                lost_closed_pnl=sum(r["C0_pnl"] for r in lost if r["C0_exit"]),
                added_closed_pnl=sum(r["C_pnl"] for r in added if r["C_exit"]),
                lost_cash_pnl=sum(
                    r["C0_pnl"]
                    for r in lost
                    if r["C0_exit"] and r["C_reason"] == "cash"
                ),
            )
        )
        for cohort in ("all", "winner", "actual50"):
            base = [
                r
                for r in details
                if r["key"] == k
                and active(r["entry"], p)
                and (cohort == "all" or r[cohort])
            ]
            for level in (2, 3, 4):
                z = [r for r in base if r["level"] == level]
                stages.append(
                    dict(
                        **tag,
                        cohort=cohort,
                        level=level,
                        eligible=len(z),
                        touched=sum(r["trigger_days"] > 0 for r in z),
                        sent=sum(r["attempts"] > 0 for r in z),
                        reached=total(z, "reached"),
                        partial=total(z, "partial"),
                        any_out=sum(r["left_close"] + r["left_open"] > 0 for r in z),
                        any_ex=sum(r["ex_open"] + r["ex_close"] > 0 for r in z),
                        any_cash=sum(r["cash"] > 0 for r in z),
                        amount=total(z, "amount"),
                    )
                )
            press.append(
                dict(
                    **tag,
                    cohort=cohort,
                    **{
                        n: total(base, n)
                        for n in [
                            "trigger_days",
                            "left_close",
                            "ex_close",
                            "attempts",
                            "full",
                            "partial",
                            "cash",
                            "pre_short",
                            "new_crowd",
                            "earlier_add",
                            "left_open",
                            "ex_open",
                            "below",
                            "no_quote",
                            "expired",
                            "amount",
                        ]
                    },
                )
            )
for name, rows in [
    ("summary", accounts),
    ("common", common),
    ("rolling", roll),
    ("winners", winaudit),
    ("trades", alltrades),
    ("ladder", details),
    ("cash", press),
    ("stages", stages),
    ("pairs", pairs),
    ("switches", switch),
    ("add_fills", sorted(layerfills, key=lambda r: (r["day"], r["key"], r["symbol"]))),
]:
    write(name + ".csv", rows)
assert len(layerfills) == len(data("adds"))
for row in press:
    same(
        row["attempts"],
        sum(
            row[x]
            for x in (
                "full",
                "partial",
                "cash",
                "left_open",
                "ex_open",
                "below",
                "no_quote",
                "expired",
            )
        ),
    )
checks = json.loads((OUT / "raw_check.json").read_text())
checks.update(
    verified_012=len(data("ledger_check")),
    frozen_lists=1020,
    common_events=len(events),
    winner_rows=len(winaudit),
    accounts=len(accounts),
    max_cash_nav_error=max(float(q["max_error"]) for q in stats.values()),
)
(OUT / "verification.json").write_text(json.dumps(checks, indent=2))
print(checks)
