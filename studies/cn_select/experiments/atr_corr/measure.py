"""Audit order sizes from prior NAV, then evaluate accounts, events and displaced entries."""

from collections import Counter, defaultdict
from math import floor, isclose
import json
import numpy as np
from settings import ROOT, SRC, OUT, read, write, specs, plan, digest
from trade_review import dates, detail


def data(n):
    return read(OUT / (n + ".csv"))


def group(n):
    index = defaultdict(list)
    for r in data(n):
        index[r["key"], r["arm"]].append(r)
    return index


def eq(a, b):
    assert isclose(float(a), float(b), abs_tol=0.00001, rel_tol=1e-9), (a, b)


def event(r):
    return r["symbol"], r["entry"]


def total(z, col):
    return sum(float(r[col]) for r in z)


def mean(z, col):
    return float(np.mean([float(t[col]) for t in z if t[col] != ""]))


def sharpe(x):
    return np.sqrt(252) * x.mean() / x.std(ddof=1)


def depth(z):
    return {"l" + str(i): sum(r["levels"] >= i for r in z) for i in range(1, 5)}


def lot(q):
    return floor(q / 100) * 100


def predicates(o):
    return {"cash_limited": "partial", "insufficient_cash": "cash", "": "full"}.get(
        o["reason"], o["reason"]
    )


gates = ("industry", "correlation", "industry+correlation")
assert all(
    digest(ROOT / p) == h
    for p, h in json.loads((OUT / "inputs.json").read_text()).items()
)
proof = json.loads((OUT / "raw_check.json").read_text())
checks = Counter()
first = group("first")
attempts = group("add_orders")
breadth = group("breadth")
exposures = group("concentration")
schedule = {}
for k in specs:
    weeks = {
        r["effective"]: set(r["symbols"].split(","))
        for r in read(SRC / "schedules" / (k + ".csv"))
    }
    for day in dates:
        if day in weeks:
            pool = weeks[day]
        schedule[k, day] = pool
prior = {
    (q["key"], q["period"]): q
    for q in read(SRC / "summary015.csv")
    if q["fund"] == "finite" and q["arm"] == "C"
}
events = read(SRC / "events.csv")
winners = {event(r): r for r in events if r["exit"] and r["day50"]}
assert len(winners) == 40 and sum(d >= "2022" for s, d in winners) == 16
raw = {
    (q["key"], q["arm"], q["symbol"], q["entry"]): q for q in data("independent_trades")
}
stats = {(q["key"], q["arm"], q["period"]): q for q in data("independent")}
start = {"full": dates[0], "2022+": "2022-01-04"}
books = {}
orders = {}
summary = []
matched = []
common = []
trades = []
fills = []
rolling = []
pressure = []
layers = []
pairs = []
switches = []


def why(ref, s, d, sig):
    if (s, d) in books[ref]:
        return books[ref][s, d]["entry_status"]
    if any(
        t == s and x <= sig < (r["exit"] or "9999") for (t, x), r in books[ref].items()
    ):
        return "held"
    if s not in schedule[ref[0], sig]:
        return "not_selected"
    o = orders[ref][s, sig]
    assert o["status"] in ("CANCELLED", "REJECTED")
    return predicates(o)


def sizes(r, added):
    day = r["day"]
    if not day:
        return
    e = prev[day]
    eq(r["previous_equity"], e)
    assert r["asof"] == previous[day]
    if not r["op"]:
        return
    n, price, cash = float(r["n"]), float(r["op"]) * 1.0005, float(r["before"])
    eq(price, r["price"])
    eq(r["atr_pct"], n / price * 100)
    risk = lot(e * 0.005 / (2 * n))
    capital = lot(e * 0.05 / price)
    available = lot(cash / (price * 1.0005))
    assert (risk, capital, available) == tuple(
        int(r[c]) for c in ("risk_qty", "fund_qty", "cash_qty")
    )
    request = int(r["first_request"])
    if added:
        head = entries[event(r)]
        assert request == int(head["first_request"])
        eq(n, head["n"])
    cap = (
        request
        if arm == "C"
        else min(risk, capital)
        if added
        else min(request, risk, capital)
    )
    assert int(r["requested"]) == cap
    q = int(r["filled"])
    valid = r["reason"] in (
        "full",
        "partial",
        "cash_limited",
        "cash",
        "insufficient_cash",
        "below_lot",
        "risk_below_lot",
    )
    assert q == (min(cap, available) if valid else 0)
    eq(q * price * 0.0005, r["commission"])
    eq(cash - q * price * 1.0005, r["after"])
    if q and arm != "C":
        assert q * price <= e * 0.05 + 1e-5 and q * 2 * n <= e * 0.005 + 1e-5
        if added and q > request:
            checks["adds_above_first_request"] += 1
        if added and q > int(head["filled"]):
            checks["adds_above_first_fill"] += 1
    if added and q:
        eq(max(float(r["old_stop"]), price - 2 * n), r["stop"])
        assert r["signal_in"] == r["open_in"] == "1"
    checks["executable_size_rows"] += 1


previous = dict(zip(dates[1:], dates[:-1], strict=True))
for k in specs:
    for arm in plan["arms"]:
        ref = k, arm
        label = dict(scheme=k + "_" + arm, key=k, arm=arm, fund="finite")
        folder = OUT / "finite" / arm / k
        curve = read(folder / "equity_curve.csv")
        assert (
            [q["time"][:10] for q in curve] == dates == [r["day"] for r in breadth[ref]]
        )
        nav = np.array([1e7] + [float(r["equity"]) for r in curve])
        prev = dict(zip(dates, nav[:-1], strict=True))
        ret = np.diff(nav) / nav[:-1]
        for r in curve:
            assert float(r["cash"]) >= 0
            eq(
                float(r["cash"]) + float(r["receivable"]) + float(r["market_value"]),
                r["equity"],
            )
        orders[ref] = {
            (r["symbol"], r["signal_time"][:10]): r
            for r in read(folder / "orders.csv")
            if r["side"] == "BUY"
        }
        entries = {(r["symbol"], r["day"]): r for r in first[ref] if int(r["filled"])}
        added = defaultdict(list)
        for r in first[ref]:
            sizes(r, False)
            o = orders[ref][r["symbol"], r["signal"]]
            assert (
                r["first_request"] == o["requested"]
                and o["filled"] == r["filled"]
                and r["day"] == o["time"][:10]
            )
        for r in attempts[ref]:
            sizes(r, True)
            if int(r["filled"]):
                added[event(r)].append(r)
        book = books[ref] = {}
        for t in read(folder / "trades.csv"):
            s, d = t["symbol"], t["entry_time"][:10]
            f = entries[s, d]
            a = added[s, d]
            q = detail(dict(t, entry_price=f["price"]))
            units = int(t["entry_shares"])
            head_amt = int(f["filled"]) * float(f["price"])
            added_amt = total(a, "amount")
            assert units == int(f["filled"]) + total(a, "filled")
            eq(units * float(t["entry_price"]), head_amt + added_amt)
            full_amt = head_amt + added_amt
            per_share = (q["pnl"] + 1.0005 * full_amt) / units
            assert [int(r["level"]) for r in a] == list(range(2, 2 + len(a))) and len(
                a
            ) <= 3
            assert len({r["day"] for r in a}) == len(a)
            iswin = int((s, d) in winners)
            apnl = 0
            for r in a:
                pnl = per_share * int(r["filled"]) - 1.0005 * float(r["amount"])
                apnl += pnl
                fill = {u: r[u] for u in ("scheme", "day", "symbol", "level", "filled")}
                fill.update(r)
                fill.update(
                    winner=iswin,
                    exit=q["exit"],
                    exit_reason=q["reason"],
                    layer_pnl=pnl,
                    actual50=int(bool(q["day50"])),
                )
                fills.append(fill)
            eq(q["pnl"], raw[k, arm, s, d]["pnl"])
            eq(q["peak_pct"], raw[k, arm, s, d]["peak"])
            assert len(a) + 1 == int(raw[k, arm, s, d]["levels"])
            q.update(
                signal=f["signal"],
                entry_status="full" if f["reason"] == "full" else "partial",
                winner=iswin,
                levels=len(a) + 1,
                first_price=float(f["price"]),
                first_qty=int(f["filled"]),
                first_amount=head_amt,
                add_amount=added_amt,
                amount=full_amt,
                add_pnl=apnl,
                industry=f["industry"],
                snap=f["snap"],
                max_corr=f["max_corr"],
            )
            book[s, d] = q
            trades.append(dict(**label, **q))
        assert book.keys() == entries.keys()
        eq(nav[-1] - nav[0], total(book.values(), "pnl"))
        states = []
        for (s, d), v in winners.items():
            t = book.get((s, d))
            row = dict(
                **label,
                symbol=s,
                entry=d,
                ref_exit=v["exit"],
                ref_day50=v["day50"],
                status=why(ref, s, d, v["signal"]),
                later=min(
                    (x for name, x in book if name == s and d < x < v["exit"]),
                    default="",
                ),
            )
            for col in "levels amount add_amount pnl add_pnl exit reason day50 peak_pct".split():
                row[col] = t[col] if t else ""
            states.append(row)
        matched.extend(states)
        for period, lo in start.items():
            tag = dict(**label, period=period)
            j = dates.index(lo)
            vals = nav[j:]
            windows = []
            for i, d in enumerate(dates, 1):
                if i - j >= 756 and (i == len(dates) or d[:7] != dates[i][:7]):
                    v = sharpe(ret[i - 756 : i])
                    windows.append(v)
                    rolling.append(dict(**tag, end=d, sharpe=v))
            z = [t for t in book.values() if t["entry"] >= lo]
            closed = [t for t in z if t["exit"]]
            groupwin = [t for t in z if t["winner"]]
            states1 = [r for r in states if r["entry"] >= lo]
            counts = Counter(t["status"] for t in states1)
            assert counts["full"] + counts["partial"] == len(groupwin)
            assert all(t["exit"] for t in groupwin)
            w = dict(
                denom=len(states1),
                not_selected=counts["not_selected"],
                held=counts["held"],
                left_pool=counts["left_pool"],
                cash=counts["cash"],
                industry_only=counts["industry"],
                corr_only=counts["correlation"],
                both=counts[gates[2]],
                gated=sum(counts[v] for v in gates),
                partial=counts["partial"],
                **depth(groupwin),
                rate=100 * len(groupwin) / len(states1),
                actual50=sum(bool(r["day50"]) for r in groupwin),
                amount=total(groupwin, "amount"),
                pnl=total(groupwin, "pnl"),
                add_pnl=total(groupwin, "add_pnl"),
            )
            assert (
                sum(
                    w[col]
                    for col in (
                        "not_selected",
                        "held",
                        "left_pool",
                        "cash",
                        "gated",
                        "l1",
                    )
                )
                == w["denom"]
            )
            common.append(dict(**tag, **w))
            b = breadth[ref][j:]
            invested = [t for t in b if int(t["count"])]
            conc = [r for r in exposures[ref] if r["day"] >= lo]
            assert len(conc) == len(invested)
            opened = [t for t in first[ref] if t["day"] >= lo]
            extra = [t for t in attempts[ref] if t["day"] >= lo]
            cash = [t for t in extra if t["reason"] == "cash"]
            blocked = [t for t in opened if t["reason"] in gates]
            c = Counter(t["reason"] for t in opened)
            o = Counter(t["reason"] for t in extra)
            flow = dict(
                first_attempts=len(opened),
                first_fill=c["full"] + c["cash_limited"],
                first_partial=c["cash_limited"],
                first_cash=c["insufficient_cash"],
                industry_only=c[gates[0]],
                corr_only=c[gates[1]],
                both=c[gates[2]],
                gated=len(blocked),
                gated_affordable=sum(
                    min(int(t["cash_qty"]), int(t["requested"])) > 0 for t in blocked
                ),
                add_attempts=len(extra),
                add_fills=o["full"] + o["partial"],
                add_partial=o["partial"],
                add_cash=len(cash),
                pre_short=sum(int(t["if_first"]) == 0 for t in cash),
                new_crowd=sum(
                    int(t["if_first"]) > 0 and int(t["if_first_add"]) == 0 for t in cash
                ),
                earlier_add=sum(int(t["if_first_add"]) > 0 for t in cash),
                left_pool=o["left_pool"],
                ex=o["ex"],
                below_last=o["below_last"],
            )
            assert (
                flow["first_fill"] == len(z)
                and len(opened) == len(z) + flow["gated"] + flow["first_cash"]
            )
            assert flow["pre_short"] + flow["new_crowd"] + flow["earlier_add"] == len(
                cash
            )
            pressure.append(dict(**tag, **flow))
            for scope, rows in [
                ("first", opened),
                ("adds", extra),
                ("all", opened + extra),
            ]:
                bought = [r for r in rows if int(r["filled"])]
                riskpct = [
                    int(r["filled"]) * float(r["n"]) * 200 / float(r["previous_equity"])
                    for r in bought
                ]
                costpct = [
                    int(r["filled"])
                    * float(r["price"])
                    * 100
                    / float(r["previous_equity"])
                    for r in bought
                ]
                layers.append(
                    dict(
                        **tag,
                        scope=scope,
                        fills=len(bought),
                        median_atr_pct=np.median([float(r["atr_pct"]) for r in bought]),
                        atr_ge_5=sum(float(r["atr_pct"]) >= 5 for r in bought),
                        capital_limit=sum(t["binding"] == "capital" for t in bought),
                        risk_limit=sum(t["binding"] == "risk" for t in bought),
                        signal_limit=sum(t["binding"] == "signal" for t in bought),
                        cash_reduced=sum(
                            int(t["filled"]) < int(t["requested"]) for t in bought
                        ),
                        mean_risk_pct=np.mean(riskpct),
                        max_risk_pct=max(riskpct),
                        mean_cost_pct=np.mean(costpct),
                        max_cost_pct=max(costpct),
                        over_first_fill=sum(
                            int(t["filled"]) > int(entries[event(t)]["filled"])
                            for t in bought
                            if "entry" in t
                        ),
                        over_first_request=sum(
                            int(t["filled"]) > int(t["first_request"])
                            for t in bought
                            if "entry" in t
                        ),
                    )
                )
            account = dict(
                **tag,
                start_date=lo,
                end_date=dates[-1],
                start_equity=vals[0],
                end_equity=vals[-1],
                final_equity=vals[-1],
                profit=vals[-1] - vals[0],
                return_pct=100 * (vals[-1] / vals[0] - 1),
                sharpe=sharpe(ret[j:]),
                max_drawdown_pct=100 * (vals / np.maximum.accumulate(vals) - 1).min(),
                annual_vol_pct=np.std(ret[j:], ddof=1) * np.sqrt(252) * 100,
                windows=len(windows),
                hits=sum(x > 1 for x in windows),
                roll_pct=np.mean(np.array(windows) > 1) * 100,
                median_roll=np.median(windows),
                worst_roll=min(windows),
                days=len(b),
                flat=len(b) - len(invested),
                usage=mean(curve[j:], "usage_pct"),
                names=mean(b, "count"),
                effective=mean(invested, "effective"),
                top_pct=mean(invested, "top") * 100,
                top3_pct=mean(invested, "top3") * 100,
                top_nav_pct=mean(invested, "top_nav") * 100,
                **{
                    col: mean(conc, col)
                    for col in [
                        "industries",
                        "industry_top_pct",
                        "industry_hhi",
                        "unknown_pct",
                        "corr",
                        "high_pair_pct",
                        "pair_coverage_pct",
                    ]
                },
                corr_days=sum(t["corr"] != "" for t in conc),
                **flow,
                **depth(z),
                closed=len(closed),
                peak50=sum(bool(t["day50"]) for t in closed),
                loss_pct=100 * sum(t["pnl"] < 0 for t in closed) / len(closed),
                **{"w_" + col: v for col, v in w.items()},
            )
            for col, alias in [
                ("start_equity", "initial"),
                ("final_equity", "final"),
                ("return_pct", "ret"),
                ("max_drawdown_pct", "dd"),
                ("sharpe", "sharpe"),
            ]:
                eq(account[col], stats[k, arm, period][alias])
            if arm == "C":
                for col in (
                    "final_equity",
                    "profit",
                    "return_pct",
                    "max_drawdown_pct",
                    "sharpe",
                    "windows",
                    "hits",
                    "names",
                    "effective",
                    "w_l1",
                    "w_l4",
                    "w_amount",
                    "w_pnl",
                    "w_actual50",
                    "add_fills",
                    "peak50",
                ):
                    eq(account[col], prior[k, period][col])
            summary.append(account)
    for base, test in [("C", "F"), ("F", "FI"), ("F", "FR"), ("F", "FIR")]:
        x, y = (k, base), (k, test)
        items = []
        for s, d in sorted(set(books[x]) | set(books[y]), key=lambda v: v[::-1]):
            left = books[x].get((s, d))
            right = books[y].get((s, d))
            f = left or right
            row = dict(
                key=k,
                base=base,
                test=test,
                symbol=s,
                entry=d,
                signal=f["signal"],
                winner=f["winner"],
                group="same" if left and right else "lost" if left else "added",
            )
            for name, ref, t in (("base", x, left), ("test", y, right)):
                state = why(ref, s, d, f["signal"])
                row[name + "_status"] = state
                actual = next(
                    (v for v in first[ref] if v["symbol"] == s and v["day"] == d), None
                )
                if actual:
                    assert state == predicates(actual)
                    row[name + "_could_buy"] = int(
                        int(actual["cash_qty"]) > 0 and int(actual["requested"]) > 0
                    )
                else:
                    assert state == "held"
                    row[name + "_could_buy"] = ""
                for col in ("levels", "amount", "exit", "reason", "day50", "pnl"):
                    row[name + "_" + col] = t[col] if t else ""
                checks["pair_sides"] += 1
            items.append(row)
        pairs.extend(items)
        for period, lo in start.items():
            subset = [t for t in items if t["entry"] >= lo]
            same = [t for t in subset if t["group"] == "same"]
            lost = [t for t in subset if t["group"] == "lost"]
            added = [t for t in subset if t["group"] == "added"]
            cl = Counter(t["test_status"] for t in lost)
            ca = Counter(t["base_status"] for t in added)
            switch = dict(
                key=k,
                base=base,
                test=test,
                period=period,
                same=len(same),
                lost=len(lost),
                added=len(added),
                lost_cash=cl["cash"],
                lost_gate=sum(cl[v] for v in gates),
                lost_affordable_gate=sum(
                    t["test_status"] in gates and t["test_could_buy"] == 1 for t in lost
                ),
                lost_held=cl["held"],
                added_base_cash=ca["cash"],
                added_base_held=ca["held"],
                winner_lost=total(lost, "winner"),
                winner_added=total(added, "winner"),
                lost_pnl=total(lost, "base_pnl"),
                added_pnl=total(added, "test_pnl"),
                same_delta=total(same, "test_pnl") - total(same, "base_pnl"),
            )
            assert (
                len(lost)
                == switch["lost_cash"] + switch["lost_gate"] + switch["lost_held"]
            )
            assert len(added) == ca["cash"] + ca["held"]
            if period == "full":
                eq(
                    switch["same_delta"] + switch["added_pnl"] - switch["lost_pnl"],
                    float(stats[k, test, period]["final"])
                    - float(stats[k, base, period]["final"]),
                )
            switches.append(switch)


def uid(r):
    return tuple(str(r[k]) for k in ("day", "key", "symbol", "entry", "level"))


legacy = read(ROOT / "legacy_C.csv")
reproduced = [r for r in fills if r["arm"] == "C"]
assert len(legacy) == len(reproduced) == 401
for p, q in zip(sorted(legacy, key=uid), sorted(reproduced, key=uid), strict=True):
    assert uid(p) == uid(q)
    for col in "requested filled price stop layer_pnl".split():
        eq(p[col], q[col])
assert len(fills) == proof["add_fills"] and len(trades) == proof["trades"]
assert sum(t["add_fills"] for t in summary if t["period"] == "full") == len(fills)
for name, rows in [
    ("summary", summary),
    ("add_fills", sorted(fills, key=lambda r: (r["scheme"], r["day"], r["symbol"]))),
    ("common", common),
    ("winners", matched),
    ("trades", trades),
    ("switches", switches),
    ("pairs", pairs),
    ("limits", layers),
    ("pressure", pressure),
    ("rolling", rolling),
]:
    write(name + ".csv", rows)
proof.update(checks)
proof.update(
    accounts=len(books),
    periods=len(summary),
    legacy_fills=len(legacy),
    prior_ledgers=len(data("ledger_check")),
    max_cash_nav_error=max(float(x["max_error"]) for x in stats.values()),
)
(OUT / "verification.json").write_text(json.dumps(proof, indent=2))
print(proof)
