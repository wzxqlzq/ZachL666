"""Separate planned size, cash-constrained effective size, and the next actual uses of funds."""

import json
from collections import defaultdict
from math import floor, fsum

import numpy as np
from cap_audit import compact, gaps, scalar_check, sequence
from common import args, close, dump, history, read, save, setup, sha
from exposure import Paths
from extreme_replay import PIN, SPECS
from metrics import bridge, execution, paired, pc, perf, position, tagged, tot

from studies.cn_size.validation.cap_ledger import tape


def check_quantity(o, cap):
    eq = o["equity"]
    price = o["price"]
    atr = o["atr"]
    # Independent minimum-ATR expression, using original ATR for both controls.
    q = floor((eq * 0.01) / (2 * max(atr, price * 0.01)) / 100) * 100
    o.update(
        atr_low=int(round(100 * atr / price, 10) < 1),
        qty_floor_1pct=q,
        uncapped_fill="",
        cash_kept=0.0,
        blocked_by_cash=0,
        effective_cut=0,
    )
    if cap == 50:
        assert q == o["requested0"] and o["clipped"] == int(q < o["raw_qty"])
    if not o["open"]:
        return
    unit = o["open"] * 1.0005 * 1.0005
    available = floor(o["free_before"] / unit / 100) * 100
    raw = floor(eq * 0.01 / o["distance"] / 100) * 100
    v = min(raw, available)
    assert v >= o["filled"]
    o.update(
        uncapped_fill=v,
        cash_kept=(v - o["filled"]) * unit,
        blocked_by_cash=int(o["clipped"] and v == o["filled"]),
        effective_cut=int(v > o["filled"]),
    )
    if cap == 50:
        assert o["filled"] == min(
            available,
            floor(eq * 0.01 / (2 * max(atr, price * 0.01) * o["multiplier"]) / 100)
            * 100,
        )
    if not cap:
        assert v == o["filled"]


def cash_use(live, tr, base, rows):
    # FIFO bookkeeping only: never assign the same subsequent buy to two sources.
    own = {(t["signal"], t["symbol"]): t for t in tr}
    pool = []
    for o in sorted(live, key=lambda r: (r["execution"], r["rank"])):
        if not o["filled"]:
            continue
        d = o["execution"]
        s = o["symbol"]
        u = own[o["signal"], s]
        other = base.get((o["signal"], s))
        left = o["invested"] * 1.0005
        for r in pool:
            if r["balance"] <= 1e-6 or not left or (r["exit"] and d >= r["exit"]):
                continue
            amount = min(left, r["balance"])
            balance = r["balance"]
            # Cash check at this opening, holding all other cash movements constant.
            lot = o["open"] * 1.0005 * 1.0005 * 100
            before = max(o["free_before"] - balance, 0)
            needed = max(0, o["filled"] - floor(before / lot) * 100)
            rows["destinations"].append(
                dict(
                    source=r["symbol"],
                    source_day=r["entry"],
                    symbol=s,
                    name=u["name"],
                    entry=d,
                    exit=u["exit"],
                    rank=o["rank"],
                    cash_used=amount,
                    order_cost=o["invested"] * 1.0005,
                    shares=o["filled"],
                    shares_needing_balance=needed,
                    free_before=o["free_before"],
                    order_pnl=u["pnl"],
                    base_state=other["state"] if other else "no_order",
                    base_fill=other["filled"] if other else 0,
                    base_weight=other["weight_pct"] if other else 0,
                    weight=u["weight_pct"],
                )
            )
            left -= amount
            r["balance"] -= amount
        if o["effective_cut"]:
            pool.append(
                dict(
                    symbol=s,
                    name=o["name"],
                    entry=d,
                    exit=u["exit"],
                    signal=o["signal"],
                    atr_pct=o["atr_pct"],
                    equity=o["equity"],
                    uncapped_same_cash=o["uncapped_fill"],
                    qty=o["filled"],
                    invested=o["invested"],
                    weight=o["weight_pct"],
                    pnl=u["pnl"],
                    cash_kept=o["cash_kept"],
                    balance=o["cash_kept"],
                    base_fill=other["filled"] if other else 0,
                    base_weight=other["weight_pct"] if other else 0,
                )
            )
    rows["sources"] += pool
    close(
        tot(pool, "cash_kept"),
        tot(pool, "balance") + tot(rows["destinations"], "cash_used"),
    )


def main():
    a = args()
    out = a.run
    prior = out.parent / "002"
    assert sha(prior / "SHA256SUMS") == PIN
    old = {(r["account"], r["period"]): r for r in read(prior / "metrics.csv")}
    names = {r["symbol"]: r["name"] for r in read(prior / "buy_audit.csv")}
    assert set(json.loads((out / "parity.json").read_text())) == {"cap20", "base"}
    cfg, m, ts, plan = setup(a)
    h = history(a, cfg, m, plan)
    paths = Paths(h, plan)
    names.update(
        {
            r["code"].split(".")[1]
            + (".SSE" if r["code"].startswith("sh.") else ".SZSE"): r["code_name"]
            for r in read(a.data.parent / "pit_sources_20261216/hs300/2026-12-16.csv")
            if r["code"]
        }
    )
    rows = defaultdict(list)
    bases = {}
    audit = []
    books = {}
    for tag, (bp, cap) in SPECS.items():
        folder = out / "accounts" / tag
        days, oo, tr = tape(folder, bp, cap, h, m, plan, names)
        paths.audit(oo, tr)
        live = sequence(oo)
        for o in oo:
            check_quantity(o, cap)
        books[tag] = {(r["signal"], r["symbol"]): r for r in oo}
        if tag == "cap50":
            cash_use(live, tr, books["base"], rows)
        for o in oo:
            rows["buys"].append(
                dict(
                    account=tag,
                    **compact(o),
                    atr_low=o["atr_low"],
                    qty_floor=o["qty_floor_1pct"],
                    uncapped_same_cash=o["uncapped_fill"],
                    cash_kept=o["cash_kept"],
                    effective_cut=o["effective_cut"],
                )
            )
        rows["deals"] += [dict(account=tag, **t) for t in tr]
        cash = paths.episodes(oo, bp, True)
        journeys = paths.episodes(oo, bp, False)
        assert sum(t["rejects"] for t in cash) == sum(
            t["state"] == "insufficient_cash" for t in oo
        )
        raw = read(folder / "equity_curve.csv")
        for p, cut in [("full", "2017"), ("2022+", "2022")]:
            day = [t for t in days if t["day"] >= cut]
            seed = days[-len(day) - 1]["equity"] if p != "full" else m.initial_cash
            values = np.array([seed] + [t["equity"] for t in day])
            dd_i = int((values / np.maximum.accumulate(values) - 1).argmin())
            start_i = int(values[: dd_i + 1].argmax())
            orders = [o for o in oo if o["signal"] >= cut]
            sub = [t for t in live if t["signal"] >= cut]
            z = dict(
                account=tag,
                bp=bp,
                cap=cap,
                period=p,
                **perf(values),
                **position(day),
                **execution(
                    orders,
                    [r for r in cash if r["entry"] >= cut],
                    [r for r in journeys if r["entry"] >= cut],
                ),
                **gaps(cap, day, orders, sub),
            )
            z.update(
                dd_peak=day[start_i - 1]["day"]
                if start_i
                else ("2016-12-30" if p == "full" else "2021-12-31"),
                dd_trough=day[dd_i - 1]["day"],
            )
            z.update(bridge(tr, cut, z))
            scalar_check(z, raw[-len(day) :], seed)
            tech = [u for u in paths.technical.values() if u["signal"] >= cut]
            z.update(
                tech=len(tech),
                low_tech=sum(round(t["atr_pct"], 10) < 1 for t in tech),
                low_orders=sum(t["atr_low"] for t in orders),
                clipped_rate=pc(z["clipped"], len(orders)),
                clipped_cancel=sum(t["clipped"] for t in orders if not t["open"]),
                masked=sum(t["blocked_by_cash"] for t in sub),
                direct=sum(t["effective_cut"] for t in sub),
                kept_cost=tot(sub, "cash_kept"),
                oversize=sum(t["weight_pct"] > 50 for t in sub),
                over50days=sum(t["top1"] > 50 for t in day),
            )
            assert z["clipped"] == z["clipped_cancel"] + z["masked"] + z["direct"]
            if tag != "cap50":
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
                    close(z[k], float(old[tag, p][k]))
            rows["metrics"].append(z)
            done = [t for t in tr if t["exit"] and t["entry"] >= cut]
            for n in [30, 50, 100]:
                rows["winners"].append(
                    dict(account=tag, **tagged(bp, p, done, seed, n))
                )
            if tag == "base":
                bases[p] = (done, z)
            else:
                previous, bm = bases[p]
                part = paired(previous, done, bm, z)
                rows["attribution"].append(dict(account=tag, **part))
                if tag == "cap50":
                    b = {(t["signal"], t["symbol"]): t for t in previous}
                    e = {(t["signal"], t["symbol"]): t for t in done}
                    for key in sorted(b.keys() | e.keys()):
                        r = b.get(key)
                        t = e.get(key)
                        g = r or t
                        if r and t:
                            assert (r["entry"], r["exit"]) == (t["entry"], t["exit"])
                        u = dict(
                            period=p,
                            symbol=g["symbol"],
                            name=g["name"],
                            entry=g["entry"],
                            exit=g["exit"],
                            group="common" if r and t else "new" if t else "lost",
                            peak=g["peak_pct"],
                        )
                        for name, v, se in [
                            ("base", r, bm["start"]),
                            ("cap50", t, seed),
                        ]:
                            u[name + "_weight"] = v["weight_pct"] if v else 0.0
                            u[name + "_pnl"] = v["pnl"] if v else 0.0
                            u[name + "_pp"] = pc(u[name + "_pnl"], se)
                        u["diff_pp"] = u["cap50_pp"] - u["base_pp"]
                        rows["matched"].append(u)
                    close(
                        fsum(t["diff_pp"] for t in rows["matched"] if t["period"] == p)
                        + part["carry_pp"],
                        part["diff_pp"],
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
                        "orders",
                        "clipped",
                        "masked",
                        "direct",
                        "cash_episodes",
                        "missed",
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
    dump(out / "ledger_check.json", audit)


if __name__ == "__main__":
    main()
