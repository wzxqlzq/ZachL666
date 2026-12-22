"""Post-trade evaluation. 011 labels never enter replay."""

from bisect import bisect_right
from collections import Counter
from math import isclose
from statistics import median
import numpy as np
from conflict import compare
from settings import SRC, OUT, read, write, specs
from trade_review import detail, dates
from outcomes import stats, tag

modes = ["code", "rank"]
periods = ["2022+", "full"]


def key(q):
    return q["symbol"], q["entry"]


def inside(d, p):
    return p == "full" or d >= "2022"


def on(path):
    return read(OUT / path)


def pct(q):
    return np.sqrt(252) * np.mean(q) / np.std(q, ddof=1)


def amount(qs):
    return sum(q["amount"] for q in qs)


def pnl(qs):
    return sum(q["pnl"] for q in qs)


events = read(SRC / "events.csv")
winners = {key(r): r for r in events if r["day50"] and r["exit"]}
assert (
    len(winners) == 40
    and sum(d >= "2022" for s, d in winners) == 16
    and len(events) == 1064
)
swaps = compare()
print("Opening reallocation verified", len(swaps))
clock = {(r["key"], r["mode"], r["symbol"], r["day"]): r for r in swaps}
ctrl = read(SRC / "books.csv")
cc = read(SRC / "control_trials.csv")
summary = []
windows = []
trades = []
years = []
captures = []
audits = []
pairs = []
changes = []
changed_wins = []
for k in specs:
    schedules = {
        r["effective"]: r["symbols"].split(",")
        for r in read(SRC / f"schedules/{k}.csv")
    }
    weeks = sorted(schedules)
    paths = {}
    reasons = {}
    for m in modes:
        file = f"{m}/{k}/"
        orders = on(file + "orders.csv")
        buys = {
            (r["symbol"], r["signal_time"][:10]): r
            for r in orders
            if r["side"] == "BUY"
        }
        curve = on(file + "equity_curve.csv")
        assert [r["time"][:10] for r in curve] == dates
        nav = np.array([1e7] + [float(r["equity"]) for r in curve])
        daily = np.diff(nav) / nav[:-1]
        usage = np.array([float(r["usage_pct"]) for r in curve])
        for y in sorted({x[:4] for x in dates}):
            ids = [i for i, x in enumerate(dates) if x.startswith(y)]
            years.append(
                dict(
                    key=k,
                    mode=m,
                    year=y,
                    start=nav[ids[0]],
                    end=nav[ids[-1] + 1],
                    ret=100 * (nav[ids[-1] + 1] / nav[ids[0]] - 1),
                )
            )
        book = {}
        for raw in on(file + "trades.csv"):
            q = detail(raw)
            s, d = key(q)
            t = clock[k, m, s, d]
            n = int(raw["entry_shares"])
            assert n == int(t["code_qty" if m == "code" else "rank_qty"]) > 0
            assert isclose(float(raw["entry_price"]), t["price"])
            q.update(
                **tag(q),
                signal=t["signal"],
                rank=t["rank"],
                filled=n,
                requested=int(t["requested"]),
                amount=n * float(raw["entry_price"]),
                partial=int(n < int(t["requested"])),
                exact50=int((s, d) in winners),
                conflict=t["conflict"],
                shift=t["change"],
            )
            assert (s, d) not in book
            book[s, d] = q
            trades.append(dict(key=k, mode=m, **q))
        paths[m] = book
        assert abs(1e7 + pnl(book.values()) - nav[-1]) < 0.001
        group = []
        for r in events:
            s, d = key(r)
            sig = r["signal"]
            o = buys.get((s, sig))
            held = any(
                q["symbol"] == s and q["entry"] <= sig < (q["exit"] or "9999")
                for q in book.values()
            )
            selected = s in schedules[weeks[bisect_right(weeks, sig) - 1]]
            match = book.get((s, d))
            if match:
                assert (
                    selected
                    and o
                    and o["status"] == "FILLED"
                    and match["exit"] == r["exit"]
                    and match["day50"] == r["day50"]
                )
                why = "partial" if match["partial"] else "full"
            elif held:
                why = "held"
            elif not selected:
                why = "not_selected"
            elif o and o["reason"] == "insufficient_cash":
                why = "cash"
            elif o and o["reason"] == "left_pool":
                why = "dropped"
            else:
                raise AssertionError((s, d, o))
            reasons[m, s, d] = why
            row = dict(
                key=k,
                mode=m,
                symbol=s,
                signal=sig,
                entry=d,
                exit=r["exit"],
                first50=r["day50"],
                winner=int((s, d) in winners),
                reason=why,
                amount=match["amount"] if match else 0,
                net_pnl=match["pnl"] if match else 0,
                later=min(
                    (
                        v["entry"]
                        for v in book.values()
                        if v["symbol"] == s and d < v["entry"] < (r["exit"] or "9999")
                    ),
                    default="",
                ),
            )
            group.append(row)
            audits.append(row)
        for p in periods:
            a = 0 if p == "full" else dates.index("2022-01-04")
            eq = nav[a:]
            ret = daily[a:]
            vals = []
            for i, d in enumerate(dates, 1):
                if (i == len(dates) or dates[i][:7] != d[:7]) and i - a >= 756:
                    v = pct(daily[i - 756 : i])
                    windows.append(
                        dict(
                            key=k,
                            mode=m,
                            period=p,
                            start=dates[i - 756],
                            end=d,
                            sharpe=v,
                        )
                    )
                    vals.append(v)
            local = [q for q in book.values() if inside(q["entry"], p)]
            approved = [q for q in local if q["day50"] and q["exit"]]
            direct = [q for q in approved if q["exact50"]]
            w = [q for q in group if q["winner"] and inside(q["entry"], p)]
            c = Counter(q["reason"] for q in w)
            assert len(direct) == c["full"] + c["partial"]
            refs = [r for r in ctrl if r["fund"] == "finite" and r["period"] == p]
            trials = [r for r in cc if r["fund"] == "finite" and r["period"] == p]
            assert len(refs) == len(trials) == 100
            summary.append(
                dict(
                    key=k,
                    mode=m,
                    period=p,
                    initial=eq[0],
                    final=eq[-1],
                    profit=eq[-1] - eq[0],
                    ret=100 * (eq[-1] / eq[0] - 1),
                    annual=100 * ((eq[-1] / eq[0]) ** (252 / len(ret)) - 1),
                    sharpe=pct(ret),
                    dd=100 * (eq / np.maximum.accumulate(eq) - 1).min(),
                    avg_usage=usage[a:].mean(),
                    hits=sum(x > 1 for x in vals),
                    windows=len(vals),
                    rate=100 * sum(x > 1 for x in vals) / len(vals),
                    amount=amount(local),
                    partial=sum(q["partial"] for q in local),
                    rejected=sum(
                        r["reason"] == "insufficient_cash" and inside(r["time"], p)
                        for r in buys.values()
                    ),
                    winner_amount=amount(approved),
                    winner_pnl=pnl(approved),
                    exact=len(direct),
                    exact_amount=amount(direct),
                    exact_pnl=pnl(direct),
                    random_ret=median(float(r["ret"]) for r in refs),
                    random_sharpe=median(float(r["sharpe"]) for r in refs),
                    random_exact=median(int(r["winners"]) for r in trials),
                    **stats(local),
                )
            )
            captures.append(
                dict(
                    key=k,
                    mode=m,
                    period=p,
                    total=len(w),
                    caught=len(direct),
                    rate=100 * len(direct) / len(w),
                    **{
                        q: c[q]
                        for q in (
                            "full",
                            "partial",
                            "not_selected",
                            "cash",
                            "held",
                            "dropped",
                        )
                    },
                    later=sum(
                        r["later"] != "" and r["reason"] not in ("full", "partial")
                        for r in w
                    ),
                    amount=amount(direct),
                    pnl=pnl(direct),
                    demand=sum(
                        q["requested"] * clock[k, m, q["symbol"], q["entry"]]["price"]
                        for q in direct
                    ),
                    high_inputs=sum(q["amount"] for q in direct if q["conflict"]),
                )
            )
    for s, d in sorted(winners, key=lambda t: (t[1], t[0])):
        data = {}
        for m in modes:
            t = clock.get((k, m, s, d))
            q = paths[m].get((s, d), {})
            data.update(
                {
                    m + "_" + f: v
                    for f, v in dict(
                        state=reasons[m, s, d],
                        rank=t["rank"] if t else "",
                        requested=t["requested"] if t else "",
                        filled=q.get("filled", 0),
                        amount=q.get("amount", 0),
                        pnl=q.get("pnl", 0),
                        conflict=t["conflict"] if t else 0,
                    ).items()
                }
            )
        local = clock.get((k, "code", s, d))
        changed_wins.append(
            dict(
                key=k,
                symbol=s,
                entry=d,
                first50=winners[s, d]["day50"],
                peak_pct=winners[s, d]["peak_pct"],
                **data,
                direct_delta=local["delta"] if local else 0,
                delta_amount=data["rank_amount"] - data["code_amount"],
                delta_pnl=data["rank_pnl"] - data["code_pnl"],
            )
        )
    subset = []
    for s, d in sorted(
        set(paths["code"]) | set(paths["rank"]), key=lambda t: (t[1], t[0])
    ):
        u = paths["code"].get((s, d), {})
        v = paths["rank"].get((s, d), {})
        q = u or v
        if u and v:
            assert u["exit"] == v["exit"] and u["day50"] == v["day50"]
        side = "same" if u and v else ("added" if v else "lost")
        t = clock.get((k, "code", s, d))
        direct = t["delta"] if t else 0
        da = v.get("amount", 0) - u.get("amount", 0)
        dp = v.get("pnl", 0) - u.get("pnl", 0)
        row = dict(
            key=k,
            symbol=s,
            entry=d,
            exit=q["exit"],
            pair=side,
            peak_pct=q["peak_pct"],
            peak50=int(bool(q["exit"] and q["day50"])),
            exact50=q["exact50"],
            code_amount=u.get("amount", 0),
            rank_amount=v.get("amount", 0),
            delta_amount=da,
            code_pnl=u.get("pnl", 0),
            rank_pnl=v.get("pnl", 0),
            delta_pnl=dp,
            code_shadow_change=t["change"] if t else "no_order",
            direct_delta=direct,
            residual=da - direct,
        )
        pairs.append(row)
        subset.append(row)
    for p in periods:
        for side in ("same", "added", "lost", "all"):
            z = [
                q
                for q in subset
                if inside(q["entry"], p) and side in (q["pair"], "all")
            ]
            ended = [q for q in z if q["exit"]]
            changes.append(
                dict(
                    key=k,
                    period=p,
                    pair=side,
                    n=len(z),
                    closed=len(ended),
                    own50=sum(q["peak50"] for q in z),
                    exact50=sum(q["exact50"] for q in z),
                    larger=sum(q["delta_amount"] > 0.01 for q in z),
                    smaller=sum(q["delta_amount"] < -0.01 for q in z),
                    add=sum(max(0, q["delta_amount"]) for q in z),
                    cut=sum(max(0, -q["delta_amount"]) for q in z),
                    direct_switch=sum(
                        q["code_shadow_change"] in ("promoted", "displaced") for q in z
                    ),
                    **{
                        x: sum(q[x] for q in z)
                        for x in (
                            "code_amount",
                            "rank_amount",
                            "delta_amount",
                            "code_pnl",
                            "rank_pnl",
                            "delta_pnl",
                        )
                    },
                    realized_delta=sum(q["delta_pnl"] for q in ended),
                    marked_delta=sum(q["delta_pnl"] for q in z if not q["exit"]),
                )
            )
for name, rows in [
    ("summary", summary),
    ("capture", captures),
    ("winner_change", changed_wins),
    ("trades", trades),
    ("events", audits),
    ("pairs", pairs),
    ("changes", changes),
    ("rolling", windows),
    ("annual", years),
]:
    write(name + ".csv", rows)
print(
    "Matched independent events and accounts",
    len(audits),
    len(trades),
    len(changed_wins),
)
