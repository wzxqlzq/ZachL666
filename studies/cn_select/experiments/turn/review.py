"""Tag by original signal week. Attribute net P&L daily, including ex events and open positions."""

from collections import defaultdict
import numpy as np
from settings import SRC, OUT, read, write, specs
from study import interval, sharpe
from trade_review import dates, di, si, prices, adjust, detail
from statistics import median


def average(x):
    return sum(x) / len(x) if x else None


def rate(x):
    return 100 * sum(x) / len(x) if x else None


def cohort(k, period, side, entries):
    closed = [q for q in entries if q["exit"]]
    active = [q for q in entries if not q["exit"]]
    big = [q for q in closed if q["weight"] >= 1]
    r = dict(
        key=k,
        period=period,
        role=side,
        entries=len(entries),
        closed=len(closed),
        open=len(active),
        big=len(big),
        win=rate([q["net_pct"] > 0 for q in closed]),
        mean_net=average([q["net_pct"] for q in closed]),
        median_net=median(q["net_pct"] for q in closed) if closed else None,
        mean_weight=average([q["weight"] for q in entries]),
        tiny=sum(q["weight"] < 1 for q in entries),
        cost=sum(q["notional"] for q in entries),
        net_closed=sum(q["pnl"] for q in closed),
        open_pnl=sum(q["pnl"] for q in active),
        stop_rate=rate([q["reason"] == "fixed_stop" for q in closed]),
        short_stop=rate(
            [q["reason"] == "fixed_stop" and q["sessions"] <= 10 for q in closed]
        ),
    )
    for level in [30, 50, 100]:
        f = "day" + str(level)
        peak = [q for q in closed if q[f]]
        net = [q for q in closed if q["net_pct"] >= level]
        assert all(bool(q[f]) == (q["peak_pct"] >= level - 1e-9) for q in closed)
        for field, value in [("peak", len(peak)), ("net", len(net))]:
            r[field + str(level)] = value
            r[field + str(level) + "pct"] = (
                100 * value / len(closed) if closed else None
            )
        r[f"big{level}"] = rate([bool(q[f]) for q in big])
        r[f"open{level}"] = sum(bool(q[f]) for q in active)
        r[f"money{level}"] = (
            100 * sum(q["notional"] for q in peak) / sum(q["notional"] for q in closed)
            if closed
            else None
        )
        r[f"pnl{level}"] = sum(q["pnl"] for q in peak)
    return r


def detail_account(k, folder, tags):
    n = len(dates)
    equity = read(folder / "equity_curve.csv")
    assert dates == [q["time"][:10] for q in equity]
    nav = np.array([1e7] + [float(q["equity"]) for q in equity])
    parts = ["shared", "added"]
    amount = np.zeros((n, 2))
    changes = np.zeros((n, 2))
    held = np.zeros((n, 2))
    dividend = defaultdict(float)
    added = defaultdict(int)
    for x in read(folder / "entitlements.csv"):
        if x["kind"] == "ex":
            dividend[x["symbol"], x["day"]] += float(x["dividend"])
            added[x["symbol"], x["day"]] += int(x["shares_added"])
    buys = {
        (q["symbol"], q["time"][:10]): q
        for q in read(folder / "orders.csv")
        if q["side"] == "BUY" and q["status"] == "FILLED"
    }
    trades = []
    for t in read(folder / "trades.csv"):
        item = detail(t)
        s = item["symbol"]
        start = item["entry"]
        end = item["exit"]
        a, b = di[start], di[end] if end else n
        tag = tags[k, s, start]
        role = tag["role"]
        j = parts.index(role)
        buy = buys[s, start]
        qty = int(buy["filled"])
        cost = qty * float(buy["fill_price"])
        fee = float(buy["commission"])
        assert int(t["entry_shares"]) == qty and float(t["rights_cost"]) == 0
        val = 0
        div = 0
        previous = 0
        for d in range(a, b):
            when = dates[d]
            div += dividend.get((s, when), 0)
            qty += added.get((s, when), 0)
            i = si[s]
            if np.isfinite(prices[i, d]):
                val = round(prices[i, d] * adjust[i, d], 2)
            else:
                val *= adjust[i, d] / adjust[i, d - 1]
            assert val > 0
            mv = qty * val
            mark = mv - cost - fee + div
            held[d, j] += 1
            amount[d, j] += mv
            changes[d, j] += mark - previous
            previous = mark
        if end:
            changes[b, j] += item["pnl"] - previous
        else:
            assert abs(previous - item["pnl"]) < 1.0e-4
        trades.append(
            dict(
                key=k,
                role=role,
                week=tag["week"],
                **item,
                qty=buy["filled"],
                price=buy["fill_price"],
                notional=cost,
                weight=100 * cost / nav[a],
                limited=buy["reason"] == "cash_limited",
            )
        )
    assert len(trades) == len(buys)
    np.testing.assert_allclose(
        amount.sum(axis=1),
        [float(q["market_value"]) for q in equity],
        rtol=0,
        atol=1e-4,
    )
    np.testing.assert_allclose(changes.sum(axis=1), np.diff(nav), rtol=0, atol=1e-4)
    assert (held.sum(axis=1) == [int(q["positions"]) for q in equity]).all()
    return trades, nav, amount, changes, held


def run():
    tags = {
        (r["key"], r["symbol"], r["entry"]): r for r in read(OUT / "entry_roles.csv")
    }
    orders = read(OUT / "buy_orders.csv")
    ref = read(SRC / "verified_random_hits.csv")
    n = len(dates)
    recent = di["2022-01-04"]
    periods = {"all": (0, n), "post": (recent, n), "pre": (0, recent)}
    for year in range(2017, 2027):
        idx = [j for j, d in enumerate(dates) if d[:4] == str(year)]
        periods[str(year)] = (idx[0], idx[-1] + 1)
    cohorts = []
    daily = []
    alltrades = []
    contribution = []
    for k in specs:
        trades, nav, mv, change, count = detail_account(k, OUT / "cases" / k, tags)
        alltrades.extend(trades)
        for i, date in enumerate(dates):
            daily.append(
                dict(
                    key=k,
                    day=date,
                    account=nav[i + 1],
                    shared_value=mv[i, 0],
                    added_value=mv[i, 1],
                    cash=nav[i + 1] - mv[i].sum(),
                    shared_gain=change[i, 0],
                    added_gain=change[i, 1],
                    shared_count=int(count[i, 0]),
                    added_count=int(count[i, 1]),
                )
            )
        for per, (a, b) in periods.items():
            items = [t for t in trades if a <= di[t["entry"]] < b]
            cohorts.append(cohort(k, per, "all", items))
            for j, role in enumerate(["shared", "added"]):
                entries = [t for t in items if t["role"] == role]
                calls = [
                    o
                    for o in orders
                    if o["key"] == k
                    and o["role"] == role
                    and o["decision"]
                    and a <= di[o["decision"]] < b
                ]
                assert sum(o["status"] == "FILLED" for o in calls) == len(entries)
                peak = cohort(k, per, role, entries)
                cohorts.append(peak)
                weight = 100 * mv[a:b, j] / nav[a + 1 : b + 1]
                net = change[a:b, j].sum()
                contribution.append(
                    dict(
                        key=k,
                        period=per,
                        role=role,
                        signals=len(calls),
                        fills=len(entries),
                        rejected=sum(o["reason"] == "insufficient_cash" for o in calls),
                        cancelled=sum(o["status"] == "CANCELLED" for o in calls),
                        limited=sum(t["limited"] for t in entries),
                        weight=weight.mean(),
                        max_weight=weight.max(),
                        days=int((weight > 0).sum()),
                        hold=count[a:b, j].mean(),
                        amount=net,
                        points=100 * net / nav[a],
                        start=nav[a],
                        end=nav[b],
                    )
                )
            assert (
                abs(sum(x["amount"] for x in contribution[-2:]) - nav[b] + nav[a])
                < 1e-4
            )
    write("cohorts.csv", cohorts)
    write("contribution.csv", contribution)
    write("daily_roles.csv", daily)
    base = {(t["symbol"], t["entry"]) for t in alltrades if t["key"] == "R4_long"}
    write(
        "trade_details.csv",
        [dict(**t, base_match=(t["symbol"], t["entry"]) in base) for t in alltrades],
    )
    roll = read(OUT / "rolling.csv")
    windows = {(r["key"], r["period"]): r for r in roll if r["n"] == "756"}
    stats = read(OUT / "periods.csv")
    omit = read(OUT / "omit_year.csv")
    compared = []
    for p, refname in [("post", "2022+"), ("all", "full"), ("pre", "2017-21")]:
        for k in [*specs, "random"]:
            st = next(r for r in stats if r["key"] == k and r["period"] == p)
            if k != "random":
                hit = next(
                    r
                    for r in cohorts
                    if r["key"] == k and r["period"] == p and r["role"] == "all"
                )
            else:
                codes = {
                    "closed": "closed",
                    "open": "open",
                    "win": "win_pct",
                    "mean_net": "mean_net_pct",
                    "median_net": "median_net_pct",
                }
                for v in ["peak", "net"]:
                    for level in ["30", "50", "100"]:
                        codes[v + level] = v + level
                        codes[v + level + "pct"] = v + level + "_pct"
                hit = {
                    q: median(float(r[src]) for r in ref if r["period"] == refname)
                    for q, src in codes.items()
                }
            rolling = windows[k, p]
            z = {
                **st,
                **{
                    a: hit.get(a, "")
                    for a in cohorts[0]
                    if a not in ["key", "period", "role"]
                },
            }
            z.update(
                hits=rolling["hits"],
                windows=rolling["count"],
                rate=rolling["rate"],
                minimum=rolling["minimum"],
                no2024=next(
                    (
                        r["sharpe"]
                        for r in omit
                        if r["key"] == k and r["period"] == p and r["year"] == "2024"
                    ),
                    "",
                ),
            )
            compared.append(z)
    write("comparison.csv", compared)
    gate = []
    for k in specs:
        a, b = [
            next(r for r in compared if r["key"] == k and r["period"] == p)
            for p in ["all", "post"]
        ]
        ok = (
            min(float(a["sharpe"]), float(b["sharpe"])) > 1
            and float(a["dd"]) >= -25
            and min(float(a["rate"]), float(b["rate"])) >= 80
        )
        gate.append(
            dict(
                key=k,
                full=a["sharpe"],
                post=b["sharpe"],
                full_dd=a["dd"],
                full_hits=a["hits"],
                post_hits=b["hits"],
                passed=ok,
            )
        )
    write("gate.csv", gate)
    print(
        "Checked daily market values and P&L by role. Trading counts",
        len(alltrades),
        flush=True,
    )


def stress():
    out = []
    for row in read(OUT / "omitted.csv"):
        k = row["key"] + "_" + row["test"]
        path = OUT / "exclude" / k
        assert not any(
            q["symbol"] in row["symbol"].split(",") for q in read(path / "trades.csv")
        )
        nav = np.array(
            [1e7] + [float(q["equity"]) for q in read(path / "equity_curve.csv")]
        )
        r = np.diff(nav) / nav[:-1]
        for per, i in [("all", 0), ("post", di["2022-01-04"])]:
            sm = interval(r[i:, None])
            windows = [
                sharpe(r[j - 755 : j + 1])
                for j in range(i + 755, len(r))
                if j == len(r) - 1 or dates[j][:7] != dates[j + 1][:7]
            ]
            out.append(
                dict(
                    **row,
                    period=per,
                    **{z: col[0] for z, col in sm.items()},
                    wins=sum(s > 1 for s in windows),
                    n=len(windows),
                    minimum=min(windows),
                )
            )
    write("stress.csv", out)


if __name__ == "__main__":
    run()
    stress()
