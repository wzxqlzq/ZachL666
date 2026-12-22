"""Paired account deltas and time-weighted entry cohorts kept separate from marked P&L."""

from collections import Counter, defaultdict
from math import fsum, sqrt
from statistics import mean, stdev

import numpy as np
from common import args, close, read, save
from metrics import perf

TAGS = ["A", "B", "C0", "C", "D0", "D", "E", "C_dyn"]
PAIRS = [
    ("B", "A"),
    ("C", "C0"),
    ("D", "D0"),
    ("E", "C0"),
    ("C_dyn", "C0"),
    ("C_dyn", "C"),
    ("E", "C"),
]


def total(rows, k):
    return fsum(float(v[k]) for v in rows)


def avg(rows, k):
    return total(rows, k) / len(rows) if rows else 0.0


def group(rows, key):
    m = defaultdict(list)
    for r in rows:
        m[r[key]].append(r)
    return m


def main():
    out = args().run
    tab = {
        k: group(read(out / (k + ".csv")), "account")
        for k in ["daily", "execution", "attempts", "positions", "legs"]
    }
    rows = defaultdict(list)
    for period, cut in [("full", "2017"), ("2022+", "2022")]:
        stats = {}
        books = {}
        field = "pnl" if period == "full" else "post2021"
        for tag in TAGS:
            daily = [r for r in tab["daily"][tag] if r["day"] >= cut]
            t = len(daily)
            curve = read(out / "accounts" / tag / "equity_curve.csv")
            seed = 1e7 if period == "full" else float(curve[-t - 1]["equity"])
            levels = np.array([seed] + [float(r["equity"]) for r in curve[-t:]])
            k = int(np.argmin(levels / np.maximum.accumulate(levels)))
            j = int(np.argmax(levels[: k + 1]))
            days = ["initial" if period == "full" else "2021-12-31"] + [
                r["day"] for r in daily
            ]
            z = dict(
                period=period, account=tag, **perf(levels), peak=days[j], trough=days[k]
            )
            # Second estimate directly from the equity independently reconstructed from fills.
            v = top = seed
            dd = 0.0
            ret = []
            for u in daily:
                w = float(u["equity"])
                top = max(top, w)
                dd = min(dd, w / top - 1)
                ret.append(w / v - 1)
                v = w
            close(z["dd"], dd * 100)
            close(z["sharpe"], mean(ret) * sqrt(252) / stdev(ret))
            close(z["annual"], 100 * ((v / seed) ** (252 / t) - 1))
            for key in [
                "usage",
                "top1",
                "top3",
                "names",
                "principal_risk_pct",
                "stop_gap_pct",
            ]:
                z[key] = avg(daily, key)
            z["hhi"] = avg([u for u in daily if int(u["names"])], "hhi")
            z["max_weight"] = max(float(u["top1"]) for u in daily)
            z["over50"] = sum(float(u["top1"]) > 50 for u in daily)
            z["max_stop_gap"] = max(float(u["stop_gap_pct"]) for u in daily)
            z["max_principal"] = max(float(u["principal_risk_pct"]) for u in daily)
            positions = [r for r in tab["positions"][tag] if r["entry"] >= cut]
            act = [r for r in tab["legs"][tag] if r["day"] >= cut]
            held = [r for r in tab["legs"][tag] if not r["exit"] or r["exit"] >= cut]
            orders = [o for o in tab["execution"][tag] if o["day"] >= cut]
            buys = [o for o in orders if o["side"] == "BUY"]
            att = [o for o in tab["attempts"][tag] if o["day"] >= cut]
            fills = [o for o in att if int(o["filled"])]
            cnt = Counter(o["reason"] for o in att)
            bcnt = Counter(o["reason"] for o in buys)
            assert len(fills) == len(act) - len(positions)
            assert len(buys) - bcnt["insufficient_cash"] - bcnt["left_pool"] == len(
                positions
            )
            z.update(
                new_orders=len(buys),
                new_cash_reject=bcnt["insufficient_cash"],
                new_reject_pct=100 * bcnt["insufficient_cash"] / len(buys),
                firsts=len(positions),
                first_partial=bcnt["cash_limited"],
                first_partial_pct=100 * bcnt["cash_limited"] / len(positions),
                attempts=len(att),
                adds=len(fills),
                add_amt=total(fills, "amount"),
                fill_pct=100 * len(fills) / len(att) if att else 0,
                fee=total(orders, "commission"),
            )
            for rc in [
                "full",
                "insufficient_cash",
                "risk_below_lot",
                "risk_limited",
                "cash_limited",
                "ex",
                "left_pool",
                "suspended",
                "below_last",
            ]:
                z["add_" + rc] = cnt[rc]
            z["initial_below_lot"] = sum(
                r["side"] == "ADD"
                and r["reason"] == "insufficient_cash"
                and float(r["after_sells"]) < float(r["price"]) * 100.05
                for r in orders
            )
            z["after_new_below_lot"] = (
                sum(
                    r["side"] == "ADD"
                    and r["reason"] == "insufficient_cash"
                    and float(r["after_sells"]) - float(r["new_cost"])
                    < float(r["price"]) * 100.05
                    for r in orders
                )
                - z["initial_below_lot"]
            )
            z["prior_add_block"] = (
                z["add_insufficient_cash"]
                - z["initial_below_lot"]
                - z["after_new_below_lot"]
            )
            z["gap_below_line"] = sum(
                float(r["fill_price"]) < float(r["threshold"]) for r in fills
            )
            z["over1"] = sum(float(r["net_pct"]) > 1 + 1e-9 for r in fills)
            z["net_risk_max"] = max((float(r["net_pct"]) for r in fills), default=0)
            z["net_risk_avg"] = avg(fills, "net_pct")
            z["net_risk_neg"] = sum(float(r["net_pct"]) < 0 for r in fills)
            z["one_pct_would_cut"] = sum(
                int(r["cap_1pct"]) < min(int(r["requested"]), int(r["cash_limit"]))
                for r in att
                if r["cap_1pct"] != ""
            )
            z["offset_used"] = (
                sum(int(r["filled"]) > int(r["cap_without_offset"]) for r in fills)
                if tag == "C_dyn"
                else 0
            )
            z["offset_added_shares"] = (
                sum(
                    max(0, int(r["filled"]) - int(r["cap_without_offset"]))
                    for r in fills
                )
                if tag == "C_dyn"
                else 0
            )
            z["full_four"] = sum(int(r["layer_count"]) == 4 for r in positions)
            z["entry_ever_added"] = sum(int(r["layer_count"]) > 1 for r in positions)
            z["raw_first_pp"] = 0.0
            for level in range(1, 5):
                obs = [u for u in act if int(u["level"]) == level]
                vls = [u for u in held if int(u["level"]) == level]
                pnl = total(vls, field)
                carry = total([u for u in vls if u["day"] < cut], field)
                z["pnl_" + str(level)] = pnl
                z["pp_" + str(level)] = 100 * pnl / seed
                rows["layers"].append(
                    dict(
                        period=period,
                        account=tag,
                        level=level,
                        fills=len(obs),
                        partial=sum(int(r["qty"]) < int(r["requested"]) for r in obs),
                        amount=total(obs, "amount"),
                        avg_net_pct=avg(obs, "risk_pct"),
                        max_net_pct=max(
                            (float(r["risk_pct"]) for r in obs), default=0.0
                        ),
                        pnl=pnl,
                        carried_pnl=carry,
                        pp=100 * pnl / seed,
                    )
                )
            close(z["pnl"], sum(z["pnl_" + str(l)] for l in range(1, 5)))
            z["add_pnl"] = z["pnl"] - z["pnl_1"]
            z["add_pp"] = 100 * z["add_pnl"] / seed
            assets = group(held, "symbol")
            books[tag] = {}
            for s, sub in assets.items():
                p = total(sub, field)
                add = total([r for r in sub if int(r["level"]) > 1], field)
                books[tag][s] = [p, add, sub[0]["name"]]
                rows["stocks"].append(
                    dict(
                        period=period,
                        account=tag,
                        symbol=s,
                        name=sub[0]["name"],
                        pnl=p,
                        add_pnl=add,
                        pp=100 * p / seed,
                        add_pp=100 * add / seed,
                    )
                )
            maxsym = max(books[tag], key=lambda s: books[tag][s][1])
            z["leading_add"] = books[tag][maxsym][2] if fills else ""
            z["leading_add_pnl"] = books[tag][maxsym][1]
            z["other_add_pnl"] = z["add_pnl"] - z["leading_add_pnl"]
            del z["raw_first_pp"]
            stats[tag] = z
            rows["metrics"].append(z)
            print(
                period,
                tag,
                *[
                    round(z[k], 4)
                    for k in [
                        "annual",
                        "sharpe",
                        "dd",
                        "top3",
                        "attempts",
                        "adds",
                        "net_risk_max",
                        "add_pp",
                    ]
                ],
                flush=True,
            )
        for test, ref in PAIRS:
            u, v = stats[test], stats[ref]
            sub = dict(period=period, account=test, control=ref)
            for k in [
                "annual",
                "sharpe",
                "dd",
                "top1",
                "top3",
                "new_reject_pct",
                "pp_1",
                "pp_2",
                "pp_3",
                "pp_4",
                "add_pp",
                "cumulative",
                "pnl",
            ]:
                sub[k] = u[k] - v[k]
            close(sub["pp_1"] + sub["add_pp"], sub["cumulative"])
            rows["comparisons"].append(sub)
            parts = []
            for s in books[test].keys() | books[ref].keys():
                x, y, a = books[test].get(s, (0.0, 0.0, ""))
                b, c, n = books[ref].get(s, (0.0, 0.0, ""))
                diff = 100 * (x / u["start"] - b / v["start"])
                add = 100 * (y / u["start"] - c / v["start"])
                parts.append(
                    dict(
                        period=period,
                        account=test,
                        control=ref,
                        symbol=s,
                        name=a or n,
                        diff_pp=diff,
                        first_pp=diff - add,
                        add_pp=add,
                    )
                )
            close(total(parts, "diff_pp"), sub["cumulative"])
            rows["attribution"] += sorted(
                parts, key=lambda r: (-abs(r["diff_pp"]), r["symbol"])
            )
    for key, vals in rows.items():
        save(out / (key + ".csv"), vals)


if __name__ == "__main__":
    main()
