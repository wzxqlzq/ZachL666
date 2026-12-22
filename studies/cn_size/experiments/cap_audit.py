"""Diagnostics use original price paths and order records. No alternative ordering is simulated."""

import json
from collections import defaultdict
from math import fsum, sqrt
from statistics import mean, stdev

import numpy as np
from cap_replay import PIN, SPECS
from common import args, close, dump, history, read, save, setup, sha
from exposure import Paths
from metrics import (
    avg,
    bridge,
    execution,
    group,
    med,
    paired,
    pc,
    perf,
    position,
    tagged,
    tot,
)

from studies.cn_size.validation.cap_ledger import tape


def scalar_check(metrics, curve, start):
    v = top = start
    dd = 0
    rates = []
    for row in curve:
        n = float(row["equity"])
        rates.append(n / v - 1)
        top = max(top, n)
        dd = min(dd, n / top - 1)
        v = n
    close(100 * dd, metrics["dd"])
    close(100 * ((v / start) ** (252 / len(rates)) - 1), metrics["annual"])
    close(mean(rates) / stdev(rates) * sqrt(252), metrics["sharpe"])
    close(mean(float(r["usage_pct"]) for r in curve), metrics["usage"])


def sequence(oo):
    for o in oo:
        o.update(
            rank="",
            count="",
            batch_cash="",
            prior_spend="",
            enough_at_start="",
            could_start_full="",
            free_pct="",
            batch_pct="",
        )
    active = [r for r in oo if r["open"] != ""]
    for day, rows in group(active, "execution").items():
        batch = sorted(rows, key=lambda t: t["symbol"])
        start = left = batch[0]["free_before"]
        for i, t in enumerate(batch, 1):
            close(left, t["free_before"])
            unit = t["open"] * 1.0005 * 1.0005
            t.update(
                rank=i,
                count=len(batch),
                batch_cash=start,
                prior_spend=start - left,
                enough_at_start=int(start >= unit * 100),
                could_start_full=int(start >= unit * t["requested"]),
                free_pct=pc(left, t["equity"]),
                batch_pct=pc(start, t["equity"]),
            )
            left -= t["invested"] * 1.0005
    return active


def compact(t):
    return {
        k: t[k]
        for k in (
            "symbol",
            "name",
            "signal",
            "execution",
            "state",
            "equity",
            "price",
            "atr_pct",
            "raw_qty",
            "requested0",
            "requested",
            "clipped",
            "target_pct",
            "open",
            "gap_pct",
            "fill",
            "filled",
            "invested",
            "weight_pct",
            "pre_slip_weight",
            "signal_risk_pct",
            "actual_risk",
            "rank",
            "count",
            "free_before",
            "batch_cash",
            "prior_spend",
            "enough_at_start",
            "could_start_full",
            "multiplier",
        )
    }


def diag_orders(tag, p, sub, seq):
    for name, chosen in [
        ("alone", [r for r in sub if r["count"] == 1]),
        ("first", [r for r in sub if r["count"] > 1 and r["rank"] == 1]),
        ("later", [r for r in sub if r["count"] > 1 and r["rank"] > 1]),
    ]:
        rej = [r for r in chosen if r["state"] == "insufficient_cash"]
        filled = [r for r in chosen if r["filled"]]
        seq.append(
            dict(
                account=tag,
                period=p,
                position=name,
                orders=len(chosen),
                days=len({t["execution"] for t in chosen}),
                full=sum(t["state"] == "full" for t in chosen),
                partial=sum(t["state"] == "cash_limited" for t in chosen),
                rejected=len(rej),
                rate=pc(len(rej), len(chosen)),
                cash_mean=avg(chosen, "free_pct"),
                cash_median=med(chosen, "free_pct"),
                prior_spend_mean=avg(chosen, "prior_spend"),
                first_cash_sufficient_one_lot=sum(r["enough_at_start"] for r in rej),
                first_cash_sufficient_full=sum(r["could_start_full"] for r in rej),
                invested=tot(filled, "invested"),
            )
        )


def gaps(cap, day, orders, live):
    buys = [t for t in live if t["filled"]]
    over = [t for t in buys if cap and t["weight_pct"] > cap + 1e-9]
    via_gap = [t for t in over if t["pre_slip_weight"] > cap + 1e-9]
    if cap:
        assert all(t["target_pct"] <= cap + 1e-9 for t in orders)
    return dict(
        clipped=sum(r["clipped"] for r in orders),
        clipped_filled=sum(r["clipped"] for r in buys),
        avg_cash_pct=avg(day, "cash_pct"),
        max_plan=max(t["target_pct"] for t in orders),
        max_fill=max(t["weight_pct"] for t in buys),
        plans_avg=avg(orders, "target_pct"),
        gap_med=med(buys, "gap_pct"),
        gap_mean=avg(buys, "gap_pct"),
        gap_up=sum(t["gap_pct"] > 0 for t in buys),
        ex_adj=sum(t["multiplier"] != 1 for t in live),
        overcap=len(over) if cap else None,
        open_over=len(via_gap) if cap else None,
        slip_only=len(over) - len(via_gap) if cap else None,
        over_by_1pp=sum(t["weight_pct"] - cap >= 1 for t in over) if cap else None,
        hold_above_cap_days=sum(t["top1"] > cap for t in day) if cap else None,
        actual_risk_avg=avg(buys, "actual_risk"),
        actual_risk_med=med(buys, "actual_risk"),
    )


def delta_detail(p, b0, b1, ref, test, out, books):
    base = {(r["signal"], r["symbol"]): r for r in b0}
    new = {(r["signal"], r["symbol"]): r for r in b1}
    for key in sorted(base.keys() | new.keys()):
        r = base.get(key)
        t = new.get(key)
        z = r or t
        if r and t:
            assert (r["entry"], r["exit"]) == (t["entry"], t["exit"])
        row = dict(
            period=p,
            symbol=z["symbol"],
            name=z["name"],
            signal=z["signal"],
            entry=z["entry"],
            exit=z["exit"],
            group="common" if r and t else "new" if t else "lost",
            peak_pct=z["peak_pct"],
            return_pct=z["net_pct"],
        )
        for side, tr, eq in [("base", r, ref["start"]), ("cap20", t, test["start"])]:
            o = books[side].get(key, {})
            row[side + "_order"] = o.get("state", "no_order")
            for k in [
                "rank",
                "count",
                "target_pct",
                "gap_pct",
                "free_pct",
                "prior_spend",
            ]:
                row[side + "_" + k] = o.get(k, "")
            for k in ["weight_pct", "invested", "pnl"]:
                row[side + "_" + k] = tr[k] if tr else 0.0
            row[side + "_contrib"] = pc(row[side + "_pnl"], eq)
        row["change_pp"] = row["cap20_contrib"] - row["base_contrib"]
        out.append(row)


def run():
    a = args()
    out = a.run
    prior = out.parent / "001"
    assert sha(prior / "SHA256SUMS") == PIN
    pins = {r[66:]: r[:64] for r in (prior / "SHA256SUMS").read_text().splitlines()}
    for f in ["orders.csv", "metrics.csv"]:
        assert sha(prior / f) == pins[f]
    names = {r["symbol"]: r["name"] for r in read(prior / "orders.csv")}
    old = {(int(r["bp"]), r["period"]): r for r in read(prior / "metrics.csv")}
    assert len(json.loads((out / "parity.json").read_text())) == 2
    cfg, m, ts, plan = setup(a)
    h = history(a, cfg, m, plan)
    paths = Paths(h, plan)
    rows = defaultdict(list)
    base = {}
    books = {}
    audit = []
    for tag, (bp, cap) in SPECS.items():
        folder = out / "accounts" / tag
        days, oo, tr = tape(folder, bp, cap, h, m, plan, names)
        paths.audit(oo, tr)
        live = sequence(oo)
        cash = paths.episodes(oo, bp, True)
        all_episodes = paths.episodes(oo, bp, False)
        assert sum(t["rejects"] for t in cash) == sum(
            t["state"] == "insufficient_cash" for t in oo
        )
        if tag in ("base", "cap20"):
            books[tag] = {(r["signal"], r["symbol"]): r for r in oo}
            rows["buy_audit"] += [dict(account=tag, **compact(r)) for r in oo]
        raw = read(folder / "equity_curve.csv")
        summary = json.loads((folder / "summary.json").read_text())
        for p, cut in [("full", "2017"), ("2022+", "2022")]:
            daily = [t for t in days if t["day"] >= cut]
            seed = days[-len(daily) - 1]["equity"] if p != "full" else m.initial_cash
            values = np.array([seed] + [t["equity"] for t in daily])
            dd_i = int((values / np.maximum.accumulate(values) - 1).argmin())
            start_i = int(values[: dd_i + 1].argmax())
            orders = [r for r in oo if r["signal"] >= cut]
            valid = [t for t in live if t["execution"] >= cut]
            subset = [t for t in live if t["signal"] >= cut]
            z = dict(
                account=tag,
                bp=bp,
                cap=cap,
                period=p,
                **perf(values),
                **position(daily),
                **execution(
                    orders,
                    [t for t in cash if t["entry"] >= cut],
                    [t for t in all_episodes if t["entry"] >= cut],
                ),
                **gaps(cap, daily, orders, subset),
            )
            z.update(
                dd_peak=daily[start_i - 1]["day"]
                if start_i
                else ("2016-12-30" if p == "full" else "2021-12-31"),
                dd_trough=daily[dd_i - 1]["day"],
            )
            z.update(bridge(tr, cut, z))
            scalar_check(z, raw[-len(daily) :], seed)
            if p == "full":
                for k, f in [
                    ("annual", "annualized_pct"),
                    ("sharpe", "sharpe"),
                    ("dd", "max_drawdown_pct"),
                    ("end", "final_equity"),
                ]:
                    close(z[k], summary[f])
            if not cap:
                for k in (
                    "start",
                    "end",
                    "sharpe",
                    "annual",
                    "usage",
                    "dd",
                    "max_top1",
                    "top1",
                    "top3",
                    "orders",
                    "partial",
                    "cash_episodes",
                    "missed",
                    "rejected",
                    "fills",
                    "closed_pnl",
                    "open_pnl",
                ):
                    close(z[k], float(old[bp, p][k]))
            rows["metrics"].append(z)
            diag_orders(tag, p, valid, rows["sequence"])
            done = [t for t in tr if t["exit"] and t["entry"] >= cut]
            for n in [30, 50, 100]:
                rows["winners"].append(
                    dict(account=tag, **tagged(bp, p, done, seed, n))
                )
            if tag == "base":
                base[p] = done, z
            else:
                b0, ref = base[p]
                parts = paired(b0, done, ref, z)
                rows["attribution"].append(dict(account=tag, **parts))
                if tag == "cap20":
                    delta_detail(p, b0, done, ref, z, rows["primary_trades"], books)
                    close(
                        fsum(
                            t["change_pp"]
                            for t in rows["primary_trades"]
                            if t["period"] == p
                        )
                        + parts["carry_pp"],
                        parts["diff_pp"],
                    )
            print(
                tag,
                p,
                *(
                    round(z[k], 4)
                    for k in [
                        "annual",
                        "sharpe",
                        "dd",
                        "top3",
                        "reject_rate",
                        "cash_episodes",
                        "missed",
                        "partial",
                    ]
                ),
                flush=True,
            )
        audit.append(
            dict(
                account=tag,
                days=len(days),
                orders=len(oo),
                fills=len(tr),
                verified=True,
            )
        )
    for name, data in rows.items():
        save(out / (name + ".csv"), data)
    dump(
        out / "verification.json",
        dict(
            accounts=audit,
            checks="Raw shares, capped signal and ex-day quantities, stop, first tradable open, cash affordability, prior buys, commissions, positions, daily equity, price-based exits, peaks, P&L, scalar performance, complete attribution",
        ),
    )


if __name__ == "__main__":
    run()
