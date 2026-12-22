"""Read-only evaluation using frozen opportunity identities and actual first fills."""

from statistics import mean
from itertools import product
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


periods = ["full", "2022+"]
arms = list(plan["groups"])
assert all(
    digest(ROOT / p) == h
    for p, h in json.loads((OUT / "inputs.json").read_text()).items()
)
prior = {(r["key"], r["arm"], r["period"]): r for r in read(SRC / "summary014.csv")}
events = read(SRC / "events.csv")
wins = {ident(q): q for q in events if q["exit"] and q["day50"]}
assert len(wins) == 40 and sum(d >= "2022" for s, d in wins) == 16
attempts = data("add_orders")
opps = data("eligibility")
first = data("first")
audit = {
    (q["key"], q["arm"], q["fund"], q["symbol"], q["entry"]): q
    for q in data("independent_trades")
}
stats = {(q["key"], q["arm"], q["fund"], q["period"]): q for q in data("independent")}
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
buckets = defaultdict(list)
for r in data("breadth"):
    buckets[r["key"], r["arm"], r["fund"]].append(r)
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
    for arm, fund in product(arms, plan["funds"]):
        ref = (k, arm, fund)
        scheme = "_".join((k, fund, arm))
        baseid = dict(scheme=scheme, key=k, arm=arm, fund=fund)

        def belongs(r, ref=ref):
            return (r["key"], r["arm"], r["fund"]) == ref

        att = defaultdict(list)
        elig = defaultdict(list)
        for r in attempts:
            if belongs(r):
                att[ident(r)].append(r)
        for r in opps:
            if belongs(r):
                elig[ident(r)].append(r)
        folder = OUT / fund / arm / k
        orders = {
            (r["symbol"], r["signal_time"][:10]): r
            for r in read(folder / "orders.csv")
            if r["side"] == "BUY"
        }

        fills = {
            (q["symbol"], q["day"]): q for q in first if belongs(q) and int(q["filled"])
        }
        trades = {}
        for trade in read(folder / "trades.csv"):
            s, d = trade["symbol"], trade["entry_time"][:10]
            f = fills[s, d]
            q = detail(dict(trade, entry_price=f["price"]))
            term = q["exit"] or "9999"
            ex = min((a for a in acts[s] if d < a <= term), default="")
            adds = att[s, d]
            done = [r for r in adds if int(r["filled"])]
            opts = elig[s, d]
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
            outside = [r for r in done if "0" in (r["signal_in"], r["open_in"])]
            assert not outside or arm == "CX"
            assert not ex or all(r["day"] < ex for r in done)
            assert all(int(r["requested"]) == int(f["requested"]) for r in done)
            out_amt = sum(float(v["amount"]) for v in outside)
            q.update(
                outside=len(outside),
                outside_amount=out_amt,
                outside_pnl=proceeds * sum(int(v["filled"]) for v in outside)
                - 1.0005 * out_amt,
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
            proof = audit[k, arm, fund, s, d]
            same(proof["peak"], q["peak_pct"])
            same(proof["pnl"], q["pnl"])
            assert int(proof["levels"]) == levels
            trades[s, d] = q
            alltrades.append(dict(**baseid, **q))
            if plan["groups"][arm]["levels"] == 1:
                continue
            for r in done:
                layerfills.append(
                    dict(
                        scheme=scheme,
                        day_fill=r["day"],
                        stock=r["symbol"],
                        layer=r["level"],
                        shares=r["filled"],
                        **r,
                        outside=int("0" in (r["signal_in"], r["open_in"])),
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
                    **baseid,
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
        book[ref] = trades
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

        labels[ref] = why
        for (s, d), v in wins.items():
            match = trades.get((s, d))
            item = dict(
                **baseid,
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
            for n in "levels outside outside_amount outside_pnl first_qty cap first_amount add_amount amount pnl add_pnl exit reason day50 peak_pct leave ex attempts cash left_close left_open ex_close ex_open".split():
                item[n] = match[n] if match else ""
            winaudit.append(item)
        curve = read(folder / "equity_curve.csv")
        assert dates == [r["time"][:10] for r in curve]
        nav = np.array([1e7] + [float(r["equity"]) for r in curve])
        ret = np.diff(nav) / nav[:-1]
        assert all(float(q["equity"]) > 0 for q in curve)
        same(nav[-1] - 1e7, sum(q["pnl"] for q in trades.values()))
        b = buckets[ref]
        assert [q["day"] for q in b] == dates
        for r in curve:
            same(
                float(r["cash"]) + float(r["receivable"]) + float(r["market_value"]),
                r["equity"],
            )
        for p in periods:
            tag = dict(**baseid, period=p)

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
            chosen = [r for r in winaudit if belongs(r) and active(r["entry"], p)]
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
            days = curve[start:]
            debt = [max(0, -float(r["cash"])) for r in days]
            gross = [float(r["market_value"]) / float(r["equity"]) * 100 for r in days]
            ratios = [
                100 * t / float(r["equity"]) for t, r in zip(debt, days, strict=True)
            ]
            held = [v for v in b[start:] if int(v["count"])]
            assert fund == "unlimited" or max(debt) == 0
            assert fund == "finite" or not any(
                t["cash"] or t["first_partial"] for t in z
            )
            fills_seg = [r for r in layerfills if belongs(r) and active(r["day"], p)]
            outside_seg = [r for r in fills_seg if r["outside"]]
            a = dict(
                **tag,
                risk_pct=plan["groups"][arm]["risk"] * 100,
                max_layers=plan["groups"][arm]["levels"],
                start=dates[start],
                end=dates[-1],
                final_equity=vals[-1],
                sharpe=sharpe(ret[start:]),
                max_drawdown_pct=100 * (vals / np.maximum.accumulate(vals) - 1).min(),
                return_pct=100 * (vals[-1] / vals[0] - 1),
                initial=vals[0],
                final=vals[-1],
                profit=vals[-1] - vals[0],
                ret=100 * (vals[-1] / vals[0] - 1),
                dd=100 * (vals / np.maximum.accumulate(vals) - 1).min(),
                hits=sum(x > 1 for x in sh),
                windows=len(sh),
                usage=mean(gross),
                max_usage=max(gross),
                debt_days=sum(t > 0 for t in debt),
                avg_debt_pct=mean(ratios),
                max_debt_pct=max(ratios),
                max_debt=max(debt),
                days=len(days),
                flat=len(days) - len(held),
                names=mean(int(r["count"]) for r in b[start:]),
                effective=mean(float(r["effective"]) for r in held),
                top_pct=100 * mean(float(r["top"]) for r in held),
                top3_pct=100 * mean(float(r["top3"]) for r in held),
                top_nav_pct=100 * mean(float(r["top_nav"]) for r in held),
                worst_roll=min(sh),
                med_roll=np.median(sh),
                add_fills=len(fills_seg),
                off_fills=len(outside_seg),
                off_positions=len(set(ident(r) for r in outside_seg)),
                off_amount=sum(float(r["amount"]) for r in outside_seg),
                off_pnl=total(outside_seg, "layer_pnl"),
                **{"w_" + n: v for n, v in common[-1].items() if n not in tag},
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
                same(a[n], stats[k, arm, fund, p][n])
            if arm in ("A", "C0", "C") and fund == "finite":
                for n, v in prior[k, arm, p].items():
                    if n not in ("key", "arm", "period"):
                        same(a[n], v)
            if p == "full":
                oracle = json.loads((folder / "summary.json").read_text())
                for n in ("final_equity", "max_drawdown_pct", "return_pct", "sharpe"):
                    same(a[n], oracle[n])
            accounts.append(a)
            if plan["groups"][arm]["levels"] == 1:
                continue
            for cohort in ("all", "winner", "actual50"):
                base = [
                    r
                    for r in details
                    if belongs(r)
                    and active(r["entry"], p)
                    and (cohort == "all" or r[cohort])
                ]
                for level in (2, 3, 4):
                    t = [r for r in base if r["level"] == level]
                    stages.append(
                        dict(
                            **tag,
                            cohort=cohort,
                            level=level,
                            eligible=len(t),
                            touched=sum(r["trigger_days"] > 0 for r in t),
                            sent=sum(r["attempts"] > 0 for r in t),
                            reached=total(t, "reached"),
                            partial=total(t, "partial"),
                            any_out=sum(
                                r["left_close"] + r["left_open"] > 0 for r in t
                            ),
                            any_ex=sum(r["ex_open"] + r["ex_close"] > 0 for r in t),
                            any_cash=sum(r["cash"] > 0 for r in t),
                            amount=total(t, "amount"),
                        )
                    )
                press.append(
                    dict(
                        **tag,
                        cohort=cohort,
                        **{
                            n: total(base, n)
                            for n in "trigger_days left_close ex_close attempts full partial cash pre_short new_crowd earlier_add left_open ex_open below no_quote expired amount".split()
                        },
                    )
                )
    contrasts = [
        ((k, left, fund), (k, right, fund))
        for fund in plan["funds"]
        for left, right in (("C0", "C"), ("D0", "D"), ("C", "D"), ("C", "CX"))
    ]
    contrasts.extend(
        ((k, arm, "finite"), (k, arm, "unlimited")) for arm in ("C", "D", "CX")
    )
    for x, y in contrasts:
        ab = dict(key=k, base=x[1], fund0=x[2], test=y[1], fund1=y[2])
        rows = []
        for t in sorted(set(book[x]) | set(book[y]), key=lambda v: (v[1], v[0])):
            a, b = book[x].get(t), book[y].get(t)
            s, d = t
            f = a or b
            group = "same" if a and b else ("added" if b else "lost")
            row = dict(
                **ab,
                symbol=s,
                entry=d,
                signal=f["first_signal"],
                winner=f["winner"],
                group=group,
            )
            for prefix, z, v in (("base_", x, a), ("test_", y, b)):
                row[prefix + "entry_status"] = labels[z](s, d, f["first_signal"])
                for field in (
                    "first_qty",
                    "first_amount",
                    "add_amount",
                    "amount",
                    "exit",
                    "reason",
                    "pnl",
                    "levels",
                    "day50",
                    "outside",
                ):
                    row[prefix + ("exit_reason" if field == "reason" else field)] = (
                        v[field] if v else ""
                    )
            rows.append(row)
        pairs.extend(rows)
        for p in periods:
            for cohort in ("all", "winner"):
                v = [
                    r
                    for r in rows
                    if active(r["entry"], p) and (cohort == "all" or r["winner"])
                ]
                both = [r for r in v if r["group"] == "same"]
                lost = [r for r in v if r["group"] == "lost"]
                added = [r for r in v if r["group"] == "added"]
                out = [r for r in both if r["test_outside"]]
                switch.append(
                    dict(
                        **ab,
                        period=p,
                        cohort=cohort,
                        same=len(both),
                        lost=len(lost),
                        added=len(added),
                        cash_lost=sum(r["test_entry_status"] == "cash" for r in lost),
                        held_lost=sum(r["test_entry_status"] == "held" for r in lost),
                        cash_added=sum(r["base_entry_status"] == "cash" for r in added),
                        held_added=sum(r["base_entry_status"] == "held" for r in added),
                        winner_lost=sum(r["winner"] for r in lost),
                        winner_added=sum(r["winner"] for r in added),
                        lost_pnl=total(lost, "base_pnl"),
                        added_pnl=total(added, "test_pnl"),
                        same_pnl_delta=total(both, "test_pnl")
                        - total(both, "base_pnl"),
                        extra_layers=sum(
                            r["test_levels"] > r["base_levels"] for r in both
                        ),
                        fewer_layers=sum(
                            r["test_levels"] < r["base_levels"] for r in both
                        ),
                        same_out=len(out),
                        out_delta=total(out, "test_pnl") - total(out, "base_pnl"),
                        changed_exit=sum(
                            r["test_exit"] != r["base_exit"] for r in both
                        ),
                        earlier_exit=sum(
                            (r["test_exit"] or "9999") < (r["base_exit"] or "9999")
                            for r in both
                        ),
                    )
                )
prior_file = ROOT / "014_add_fills.csv"
assert digest(prior_file) == next(
    line.split()[0]
    for line in (SRC / "014.sha256").read_text().splitlines()
    if line.split()[1] == "output/add_fills.csv"
)
old = read(prior_file)


def compareid(row):
    return tuple(row[f] for f in ("day", "key", "symbol", "entry", "level"))


check = [r for r in layerfills if r["arm"] == "C" and r["fund"] == "finite"]
assert len(check) == len(old) == 401
for before, new in zip(
    sorted(old, key=compareid), sorted(check, key=compareid), strict=True
):
    assert compareid(before) == compareid(new)
    for name, oldval in before.items():
        if str(new[name]) != oldval:
            same(new[name], oldval)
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
    (
        "add_fills",
        sorted(layerfills, key=lambda r: (r["day"], r["scheme"], r["symbol"])),
    ),
]:
    write(name + ".csv", rows)
assert len(layerfills) == len(data("adds"))
for row in press:
    same(
        row["attempts"],
        sum(
            row[x]
            for x in "full partial cash left_open ex_open below no_quote expired".split()
        ),
    )
checks = json.loads((OUT / "raw_check.json").read_text())
checks.update(
    verified_014=len(data("ledger_check")),
    checked_prior_fills=len(check),
    frozen_lists=1020,
    common_events=len(events),
    winner_rows=len(winaudit),
    accounts=len(book),
    period_rows=len(accounts),
    max_cash_nav_error=max(float(q["max_error"]) for q in stats.values()),
)
(OUT / "verification.json").write_text(json.dumps(checks, indent=2))
print(checks)
