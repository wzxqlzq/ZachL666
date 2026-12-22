"""Paired controls, episode risk and counterfactual stop timing. No parameter fitting."""

import json
from datetime import date
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import mean
import sys
import numpy as np

from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round10 import verify
from studies.cn_trade.validation.audit_round10 import Feed, amt, equal, SPECS
from studies.cn_trade.validation.round1 import START, rows, save, metrics
from studies.cn_trade.validation.stability_round4 import sample_scores


def frac(x, n):
    return x / n if n else None


def report(case, tag, dates, ds, ps, orders, attempts):
    start = 0 if tag == "all" else dates.index("2022-01-04")
    n = len(ds) - start
    first = dates[start]
    nav = np.array([START] + [float(r["equity"]) for r in ds])
    perf = metrics(nav[start:], dates[start:])
    rr = ds[start:]
    positions = [r for r in ps if r["entry"] >= first]
    closed = [r for r in ps if r["exit"] >= first]
    buys = [r for r in orders if r["side"] == "BUY" and r["time"][:10] >= first]
    new = [r for r in buys if r["status"] == "FILLED"]
    assert len(new) == len(positions)
    normal = [r for r in orders if r["status"] == "FILLED" and r["time"][:10] >= first]
    tests = [r for r in attempts if r["date"] >= first]
    adds = [r for r in tests if int(r["shares"])]
    fees = sum(float(x["commission"]) for x in normal + adds)
    slip = sum(
        abs(float(x["fill_price"]) - float(x["open_price"])) * int(x["filled"])
        for x in normal
    )
    slip += sum(
        abs(float(x["price"]) - float(x["open_price"])) * int(x["shares"]) for x in adds
    )

    def values(field):
        return [float(r[field]) for r in rr]

    def cnt(data, field, match):
        return sum(r[field] == match for r in data)

    big = [r for r in closed if r["peak30"] == "True"]
    obs = [r for r in closed if r["early"]]
    hits = cnt(obs, "early", "1")
    activity = sum(float(r["price"]) * int(r["shares"]) for r in adds)
    cap = sum(float(r["fill_price"]) * int(r["filled"]) for r in new)
    liq = [float(r["cash"]) / float(r["equity"]) for r in rr]
    return dict(
        case=case,
        period=tag,
        **perf,
        buys=len(new),
        closed=len(closed),
        adds=len(adds),
        attempts=len(tests),
        add_cash_fail=cnt(tests, "status", "no_cash"),
        add_partial=cnt(adds, "status", "partial"),
        ex_veto=cnt(tests, "status", "ex"),
        gap_veto=cnt(tests, "status", "gap_down"),
        quote_veto=cnt(tests, "status", "no_quote"),
        pool_veto=cnt(tests, "status", "left_pool"),
        after_partial=sum(int(r["first_filled"]) < int(r["requested"]) for r in adds),
        add_value=activity,
        initial_value=cap,
        commission=fees,
        slippage=slip,
        entry_partial=cnt(new, "reason", "cash_limited"),
        entry_reject=cnt(buys, "reason", "insufficient_cash"),
        usage=mean(values("usage")),
        cash=mean(liq),
        low_cash=sum(v < 0.01 for v in liq) / n,
        peak_weight=max(values("weight")),
        risk_avg=mean(values("risk")),
        risk_max=max(values("risk")),
        risk95=float(np.quantile(values("risk"), 0.95)),
        single_max=max(values("single")),
        mark_to_stop_max=max(values("to_stop")),
        worst_loss=max(float(x["loss_on_equity"]) for x in closed),
        max_unit_risk=max(float(x["max_risk"]) for x in positions),
        over_one=sum(float(x["max_risk"]) > 0.01 for x in positions),
        stop=cnt(closed, "reason", "fixed_stop"),
        raised_only=cnt(closed, "raised_exit", "True"),
        winners=len(big),
        confirmed=cnt(big, "close30", "True"),
        kept=sum(float(x["entry_return"]) >= 0.3 for x in big),
        kept_cost=sum(float(x["ret"]) >= 0.3 for x in big),
        winner_net=sum(float(x["net"]) for x in big),
        observed=len(obs),
        early=hits,
        early_rate=frac(hits, len(obs)),
        big_early=cnt(big, "early", "1"),
        big_obs=sum(bool(x["early"]) for x in big),
        **{"layer" + str(i): cnt(adds, "layer", str(i)) for i in (2, 3, 4)},
    )


def stop_check(feed, p, b, adds):
    # Lock C_flat buys until an earlier exit caused by ratcheting. Suppress any later layers.
    s = p["symbol"]
    first = date.fromisoformat(p["entry"])
    end = date.fromisoformat(p["exit"]) if p["exit"] else None
    n = float(p["n"])
    stop = float(b["stop"])
    q = int(b["filled"])
    cost = q * float(b["fill_price"]) + float(b["commission"])
    div = 0.0
    actual = feed.raw[s]
    order = None
    unlock = first
    by_date = {date.fromisoformat(x["date"]): x for x in adds}
    for d in feed.dates[feed.idx[first] :]:
        if d > first:
            for a in feed.h.actions.get(d, ()):
                if a.symbol != s:
                    continue
                stop = round(stop * a.multiplier, 10)
                div += amt(q, a.cash)
                bonus = int(q * (Decimal(str(a.bonus)) + Decimal(str(a.transfer))))
                q += bonus
                if bonus and a.listing:
                    unlock = max(unlock, a.listing)
        if d == end:
            break
        if d not in actual:
            continue
        if order:
            if d < unlock:
                continue
            net = q * actual[d][0] * 0.9995**2 + div - cost
            post = feed.follow(s, d) if net > 0 else None
            return dict(
                signal=order,
                earlier=d,
                alt_net=net,
                delta=net - float(p["net"]),
                early_alt=int(post >= 0.1 - 1e-12) if post is not None else None,
                post_alt=post,
            )
        if d in by_date:
            r = by_date[d]
            px = float(r["price"])
            shares = int(r["shares"])
            q += shares
            cost += px * shares * 1.0005
            stop = max(stop, px - 2 * n)
        if actual[d][3] <= stop:
            order = d
    return None


def key(t):
    return t["symbol"], t["entry"]


def pairs(feed, exit_key, ps, firsts, adds):
    base = ps[exit_key + "_C_flat"]
    same_day = {key(x): x for x in ps[exit_key + "_C"]}
    records = []
    for p in base:
        if int(p["layers"]) == 1:
            continue
        sym, entry = key(p)
        init = firsts[sym, entry]
        other = same_day.get(key(p))
        z = stop_check(feed, p, init, adds[sym, entry])
        if z is None:
            continue
        records.append(
            dict(
                exit_rule=exit_key,
                symbol=sym,
                entry=entry,
                old_exit=p["exit"],
                old_reason=p["reason"],
                old_net=p["net"],
                old_peak30=p["peak30"],
                old_early=p["early"],
                aligned=bool(other),
                matched_exit=bool(other and other["exit"] == str(z["earlier"])),
                **z,
            )
        )
    return records


def main(run):
    verify(run)
    h, _ = load(run)
    feed = Feed(h)
    dates = list(map(str, feed.dates))

    def grouped(name):
        result = defaultdict(list)
        for row in rows(run / (name + ".csv")):
            result[row["case"]].append(row)
        return result

    ds = grouped("daily")
    ps = grouped("positions")
    attempts = grouped("add_attempts")
    reports = []
    early = []
    episodes = []
    uncertainty = []
    comparisons = []
    for exit_key in ("S0", "F10"):
        daily_returns = []
        for g in SPECS:
            name = exit_key + "_" + g
            src = run / "accounts" / name
            orders = rows(src / "orders.csv")
            meta = json.loads((src / "summary.json").read_bytes())
            firsts = {
                (o["symbol"], o["time"][:10]): o
                for o in orders
                if o["side"] == "BUY" and o["status"] == "FILLED"
            }
            adds = defaultdict(list)
            for r in attempts[name]:
                if int(r["shares"]):
                    adds[r["symbol"], r["entry"]].append(r)
            if g == "C_flat":
                early += pairs(feed, exit_key, ps, firsts, adds)
            if g in ("C", "C_flat"):
                for p in ps[name]:
                    k = key(p)
                    if not adds[k]:
                        continue
                    q = sum(int(x["shares"]) for x in adds[k])
                    cost = sum(
                        int(x["shares"]) * float(x["price"]) * 1.0005 for x in adds[k]
                    )
                    n = int(firsts[k]["filled"]) + q
                    pnl = (float(p["cost"]) + float(p["net"])) * q / n - cost
                    assert len(adds[k]) + 1 == int(p["layers"])
                    episodes.append(
                        dict(
                            case=name,
                            symbol=k[0],
                            entry=k[1],
                            exit=p["exit"],
                            layers=p["layers"],
                            first_qty=firsts[k]["filled"],
                            add_qty=q,
                            added_cost=cost,
                            add_net=pnl,
                            first_net=float(p["net"]) - pnl,
                            closed=bool(p["exit"]),
                            peak30=p["peak30"],
                            raised_exit=p["raised_exit"],
                            early=p["early"],
                        )
                    )
            assert dates == [r["date"] for r in ds[name]]
            for tag in ("all", "post"):
                summary = report(
                    name, tag, dates, ds[name], ps[name], orders, attempts[name]
                )
                reports.append(summary)
                if tag == "all":
                    for f, t, scale in (
                        ("closing", "final_equity", 1),
                        ("annual", "annualized_pct", 100),
                        ("sharpe", "sharpe", 1),
                        ("drawdown", "max_drawdown_pct", 100),
                        ("commission", "commission", 1),
                    ):
                        equal(summary[f] * scale, meta[t])
            levels = np.array([START] + [float(x["equity"]) for x in ds[name]])
            daily_returns.append(np.diff(levels) / levels[:-1])
        matrix = np.array(daily_returns).T
        group_ids = list(SPECS)
        for tag, i in (("all", 0), ("post", dates.index("2022-01-04"))):
            idx = {
                r["case"].split("_", 1)[1]: r
                for r in reports
                if r["period"] == tag and r["case"].startswith(exit_key + "_")
            }
            scores = sample_scores(matrix[i:], 60, dict(draws=5000, seed=20261219))
            for a, b in (
                ("Half", "A"),
                ("C_flat", "Half"),
                ("C", "C_flat"),
                ("C", "Half"),
                ("C", "A"),
            ):
                left, right = idx[a], idx[b]
                values = scores[:, group_ids.index(a)] - scores[:, group_ids.index(b)]
                low, high = np.quantile(values, [0.025, 0.975])
                uncertainty.append(
                    dict(
                        exit_rule=exit_key,
                        period=tag,
                        group=a,
                        control=b,
                        annual=left["annual"] - right["annual"],
                        sharpe=left["sharpe"] - right["sharpe"],
                        drawdown=left["drawdown"] - right["drawdown"],
                        low=low,
                        high=high,
                    )
                )
            base = [p for p in ps[exit_key + "_C_flat"] if p["exit"] >= dates[i]]
            mapped = {key(t): t for t in ps[exit_key + "_C"]}
            direct = [
                r
                for r in early
                if r["exit_rule"] == exit_key
                and r["old_exit"]
                and r["old_exit"] >= dates[i]
            ]
            first_exit = [r for r in direct if r["old_peak30"] == "True"]
            wins = [p for p in base if p["peak30"] == "True"]
            both = [p for p in base if key(p) in mapped]
            earlier = [
                p
                for p in both
                if mapped[key(p)]["exit"] and mapped[key(p)]["exit"] < p["exit"]
            ]
            comparisons.append(
                dict(
                    exit_rule=exit_key,
                    period=tag,
                    flat_closed=len(base),
                    same_buy=len(both),
                    C_earlier=len(earlier),
                    flat_big=len(wins),
                    same_buy_big=sum(key(p) in mapped for p in wins),
                    C_earlier_big=sum(p["peak30"] == "True" for p in earlier),
                    lock_earlier=len(direct),
                    improved=sum(r["delta"] > 0 for r in direct),
                    lock_net=sum(r["delta"] for r in direct),
                    lock_earlier_big=len(first_exit),
                    big_net=sum(r["delta"] for r in first_exit),
                    other_net=sum(
                        r["delta"] for r in direct if r["old_peak30"] != "True"
                    ),
                    new_won=sum(r["early_alt"] is not None for r in direct),
                    sold_early=sum(r["early_alt"] == 1 for r in direct),
                )
            )
    save(run / "summary.csv", reports)
    save(run / "stop_changes.csv", early)
    save(run / "stop_pairs.csv", comparisons)
    save(run / "layer_pnl.csv", episodes)
    save(run / "contrasts.csv", uncertainty)
    snap(
        run,
        "validation/round10.py",
        "validation/stability_round4.py",
        "strategies/round3.py",
        "strategies/round4.py",
    )
    print(
        len(reports),
        "summaries",
        len(early),
        "earlier exits",
        len(episodes),
        "pyramided positions",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
