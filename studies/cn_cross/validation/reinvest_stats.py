"""Measure the released-cash paths and reconcile per-trade and per-month returns."""

from collections import defaultdict
import json
from math import fsum
from pathlib import Path
import sys
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write, book, INITIAL
from studies.cn_cross.validation.metrics import performance, rolling, interval, BLOCKS
from studies.cn_cross.validation.reinvest import transactions, eq

PEAK = "2019-04-08"
LOW = "2020-03-27"
TRIALS = [(PEAK, LOW), ("2021-09-23", "2022-08-03"), ("2024-11-07", "2025-04-11")]


def allocate(money, cost, rule):
    total = fsum(money.values())
    assert cost > 0 and total >= cost - 1e-5
    left = cost
    result = {}
    keys = list(money)
    if rule == "LIFO":
        keys.reverse()
    for k in keys:
        if rule == "ratio":
            x = money[k] * min(1.0, cost / total)
        else:
            x = min(money[k], left)
        if x > 0:
            result[k] = x
        money[k] -= x
        left -= x
        if money[k] < 1e-10:
            del money[k]
        if rule != "ratio" and left <= 0:
            break
    eq(left, 0)
    return result


def match(folder, days, clocks, pnl, case, rule):
    origins = {("initial", "", ""): INITIAL}
    income = defaultdict(float)
    for r in read(folder / "entitlements.csv"):
        income[r["day"]] += float(r["cash_change"])
    cash = {r["time"][:10]: float(r["cash"]) for r in read(folder / "equity_curve.csv")}
    flow = transactions(folder)
    trace = []
    sells = {(c["symbol"], c["exit"]): c for c in clocks if c["exit"]}
    payments = defaultdict(float)
    for d in days[1:]:
        if d > LOW:
            break
        if income[d]:
            origins["income", d, ""] = income[d]
        for o in flow.get(d, []):
            if o["status"] != "FILLED":
                continue
            s = o["symbol"]
            if o["side"] == "SELL":
                c = sells[s, d]
                origins[s, d, c["buy"]] = float(c["net"])
            else:
                cost = float(o["filled"]) * float(o["fill_price"]) + float(
                    o["commission"]
                )
                sources = allocate(origins, cost, rule)
                eq(fsum(sources.values()), cost)
                for (ticker, sale, buy), x in sources.items():
                    if not buy:
                        continue
                    release = sells[ticker, sale]["release"]
                    if release and d >= release:
                        continue
                    if (s, d) not in pnl:
                        continue
                    dest = pnl[s, d]
                    payments[ticker, sale] += x
                    trace.append(
                        dict(
                            case=case,
                            rule=rule,
                            source=ticker,
                            source_buy=buy,
                            sale=sale,
                            release=release,
                            target=s,
                            target_buy=d,
                            target_exit=dest["exit"],
                            old=d <= PEAK,
                            allocated=x,
                            fraction=x / cost,
                            contrib=x / cost * dest["contrib"],
                        )
                    )
        eq(fsum(origins.values()), cash[d])
    for key, x in payments.items():
        assert x <= float(sells[key]["net"]) + 1.0e-5
    return trace


def streaks(rows, meta, kind):
    events = defaultdict(list)
    for r in rows:
        if PEAK < r["exit"] <= LOW and (kind == "all" or r["buy"] > PEAK):
            events[r["exit"]].append(r)
    streak = []
    out = []
    for d in sorted(events) + [""]:
        values = events.get(d, [])
        if sum(r["net"] for r in values) < 0:
            streak.append((d, values))
        elif streak:
            trades = [r for _, group in streak for r in group]
            out.append(
                dict(
                    **meta,
                    kind=kind,
                    start=streak[0][0],
                    end=streak[-1][0],
                    sell_days=len(streak),
                    trades=len(trades),
                    negative=sum(r["net"] < 0 for r in trades),
                    net=fsum(r["net"] for r in trades),
                    contrib=fsum(r["contrib"] for r in trades),
                    symbols=" / ".join(
                        f"{day} " + ",".join(r["symbol"][:6] for r in group)
                        for day, group in streak
                    ),
                )
            )
            streak = []
    return out


def main(run, data):
    assert __debug__ and run.resolve().parent == Path("results/cn_cross").resolve()
    assert (
        verify("cn_cross") == json.loads((run / "run.json").read_bytes())["references"]
    )
    assert len(read(run / "audit.csv")) == 8
    inp = json.loads((run / "inputs.json").read_bytes())
    days = inp["days"][-2418:]
    assert (
        digest(data / "manifest.json") == inp["manifest"]
        and digest(run / "bars.npy") == inp["bar_sha"]
    )
    bars = np.load(run / "bars.npy", mmap_mode="r")
    raw = {s: bars[i, -2418:] for i, s in enumerate(inp["symbols"])}
    actions = {
        (r["symbol"], r["ex"]): float(r["multiplier"])
        for r in read(data / "cn_actions.csv")
    }
    a, b = days.index(PEAK), days.index(LOW)
    out = defaultdict(list)
    returns = {}
    series = {}
    trades = {}
    anchors = {}
    for tag, cases in [("base", "ABCD"), ("hold", "BD"), ("local", "BD")]:
        for k in cases:
            folder = run / "accounts" / tag / k
            meta = dict(mode=tag, case=k)
            v = book(folder, days, raw, actions)
            nav = v["eq"]
            returns[tag, k] = rr = np.diff(nav) / nav[:-1]
            series[tag, k] = nav
            locks = read(run / "flows" / f"{tag}_{k}_cash.csv")
            clocks = read(run / "flows" / f"{tag}_{k}_clocks.csv")
            blocked = np.array([float(r["locked"]) for r in locks]) / nav[1:]
            usage = v["values"].sum(axis=0)[1:] / nav[1:]
            for name, start, end in (
                ("all", 0, len(rr)),
                ("pre", 0, 1217),
                ("post", 1217, len(rr)),
            ):
                stats = performance(nav[start : end + 1], rr[start:end])
                roll = rolling(days[start + 1 : end + 1], rr[start:end])
                hits = sum(x > 1 for _, x in roll)
                out["metrics"].append(
                    dict(
                        **meta,
                        period=name,
                        **stats,
                        hits=hits,
                        n=len(roll),
                        rate=hits / len(roll),
                        locked=blocked[start:end].mean(),
                        max_locked=blocked[start:end].max(),
                        usage=usage[start:end].mean(),
                        buys=sum(start < i <= end for s, i in v["loc"]),
                        delayed=sum(
                            start < days.index(c["exit"]) <= end
                            and float(c["held"]) > 0
                            for c in clocks
                            if c["exit"]
                        ),
                    )
                )
            for start, end in TRIALS:
                i, j = days.index(start), days.index(end)
                out["episodes"].append(
                    dict(
                        **meta,
                        start=start,
                        end=end,
                        initial=nav[i],
                        final=nav[j],
                        ret=nav[j] / nav[i] - 1,
                        locked=blocked[i:j].mean(),
                        max_locked=blocked[i:j].max(),
                        days_locked=int(sum(blocked[i:j] > 1e-10)),
                        usage=usage[i:j].mean(),
                        buys=sum(i < u <= j for s, u in v["loc"]),
                    )
                )
            pnl = {}
            for r in read(folder / "trades.csv"):
                buy = r["entry_time"][:10]
                end = r["exit_time"][:10]
                if buy > LOW or end and end <= PEAK:
                    continue
                symbol = r["symbol"]
                key = symbol, days.index(buy)
                j = v["loc"][key]
                gain = v["pnl"][j, b] - v["pnl"][j, a]
                item = dict(
                    **meta,
                    symbol=symbol,
                    buy=buy,
                    exit=end,
                    old=buy <= PEAK,
                    closed=bool(end and end <= LOW),
                    basis=v["basis"][key],
                    weight=v["values"][j, a] / nav[a],
                    profit=gain,
                    contrib=gain / nav[a],
                    net=float(r["net_pnl"]) if end and end <= LOW else None,
                    reason=r["exit_reason"] if end and end <= LOW else "",
                )
                pnl[symbol, buy] = item
            trades[tag, k] = pnl
            out["trades"].extend(pnl.values())
            eq(fsum(r["profit"] for r in pnl.values()), nav[b] - nav[a])
            for old in [True, False]:
                part = [r for r in pnl.values() if r["old"] == old]
                out["summary"].append(
                    dict(
                        **meta,
                        old=old,
                        n=len(part),
                        losses=sum(r["profit"] < 0 for r in part),
                        closed=sum(r["closed"] for r in part),
                        loss=fsum(min(r["contrib"], 0) for r in part),
                        gain=fsum(max(r["contrib"], 0) for r in part),
                        net=fsum(r["contrib"] for r in part),
                        unclosed=fsum(r["contrib"] for r in part if not r["closed"]),
                    )
                )
            for kind in ("all", "new"):
                out["runs"].extend(streaks(pnl.values(), meta, kind))
            prev = a
            for i in range(a + 1, b + 1):
                if i == b or days[i][:7] != days[i + 1][:7]:
                    out["months"].append(
                        dict(
                            **meta,
                            start=days[prev],
                            end=days[i],
                            change=nav[i] / nav[prev] - 1,
                            contrib=(nav[i] - nav[prev]) / nav[a],
                            cumulative=nav[i] / nav[a] - 1,
                            usage=usage[prev:i].mean(),
                            locked=blocked[prev:i].mean(),
                        )
                    )
                    prev = i
            if k in "BD" and tag == "base":
                for rule in ["ratio", "FIFO", "LIFO"]:
                    traced = match(folder, days, clocks, pnl, k, rule)
                    out["trace"].extend(traced)
                    for old in (True, False):
                        legs = [r for r in traced if r["old"] == old]
                        out["funds"].append(
                            dict(
                                case=k,
                                rule=rule,
                                old=old,
                                allocated=fsum(r["allocated"] for r in legs),
                                net=fsum(r["contrib"] for r in legs),
                                loss=fsum(min(r["contrib"], 0) for r in legs),
                                gain=fsum(max(r["contrib"], 0) for r in legs),
                            )
                        )
                anchors[k] = nav[a]
            del v
    for k in "BD":
        orig = trades["base", k]
        alt = trades["local", k]
        assert np.array_equal(series["base", k][: a + 1], series["local", k][: a + 1])
        diff = 0
        for s, buy in sorted(
            orig.keys() | alt.keys(), key=lambda key: (key[1], key[0])
        ):
            x = orig.get((s, buy))
            y = alt.get((s, buy))
            if buy <= PEAK:
                assert x and y and x["profit"] == y["profit"]
            net1 = x["profit"] if x else 0
            net2 = y["profit"] if y else 0
            diff += net1 - net2
            out["bridge"].append(
                dict(
                    case=k,
                    symbol=s,
                    buy=buy,
                    category="old"
                    if buy <= PEAK
                    else "both"
                    if x and y
                    else "original"
                    if x
                    else "delayed",
                    base_cost=x["basis"] if x else 0,
                    local_cost=y["basis"] if y else 0,
                    base=net1 / anchors[k],
                    local=net2 / anchors[k],
                    delta=(net1 - net2) / anchors[k],
                )
            )
        eq(diff, series["base", k][b] - series["local", k][b])
        for year in range(2017, 2027):
            i, j = [
                f(ix for ix, d in enumerate(days) if d.startswith(str(year)))
                for f in (min, max)
            ]
            v, w = series["base", k], series["hold", k]
            x, y = v[j] / v[i - 1] - 1, w[j] / w[i - 1] - 1
            out["annual"].append(dict(case=k, year=year, base=x, hold=y, delta=x - y))
    mat = np.column_stack([returns[tag, k] for k in "BD" for tag in ("hold", "base")])
    for p, start in [("all", 0), ("post", 1217)]:
        for block in BLOCKS:
            for row in interval(mat[start:], p, block):
                k = {"B-A": "B", "D-C": "D"}.get(row.pop("comparison"))
                if k:
                    out["paired"].append(dict(case=k, **row))
    dest = run / "tables"
    dest.mkdir()
    for name, rows in out.items():
        write(dest / (name + ".csv"), rows)
        print(name, len(rows))
    print("code", digest(Path(__file__)))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
