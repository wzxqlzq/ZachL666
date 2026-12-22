"""Attribution of actual purchases to per-layer risk, value, and available cash."""

import csv
import gzip
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from math import fsum, sqrt
from statistics import mean, median, stdev

import numpy as np
from common import args, close, read, save
from metrics import perf


def meta(k):
    risk = 0.25 if k == "R025_C050" else 0.5
    cap = int(k.split("C")[1]) / 10 if "C" in k else None
    return dict(
        scheme=k,
        risk_pct=risk,
        cap_pct=cap,
        atr_threshold_pct=50 * risk / cap if cap else None,
    )


def avg(rows, key):
    return mean(float(r[key]) for r in rows) if rows else 0.0


def total(rows, key):
    return fsum(float(r[key]) for r in rows)


def peak(rows, key):
    return max(float(r[key]) for r in rows)


def pct(a, b):
    return 100 * a / b if b else 0.0


def summary(tag, prefix, cut, data, tab):
    base = meta(tag)
    raw = data["curve"]
    day = [r for r in data["daily"] if r["day"] >= cut]
    live = [r for r in day if int(r["names"])]
    n = len(day)
    seed = 1e7 if cut == "2017" else float(raw[-n - 1]["equity"])
    values = np.array([seed] + [float(r["equity"]) for r in raw[-n:]])
    i = int(np.argmin(values / np.maximum.accumulate(values)))
    j = int(np.argmax(values[: i + 1]))
    days = ["initial" if cut == "2017" else "2021-12-31"] + [r["day"] for r in day]
    metrics = perf(values)
    # Rebuild returns from the reconstructed stock book and signed cash.
    dd = 0.0
    high = last = seed
    returns = []
    for v in day:
        eq = float(v["cash"]) + float(v["stock_value"])
        close(eq, float(v["equity"]))
        high = max(high, eq)
        dd = min(dd, eq / high - 1)
        returns.append(eq / last - 1)
        last = eq
    close(100 * dd, metrics["dd"])
    close(mean(returns) * sqrt(252) / stdev(returns), metrics["sharpe"])
    close(((last / seed) ** (252 / n) - 1) * 100, metrics["annual"])
    m = dict(
        **base,
        period=prefix,
        final_equity=values[-1],
        annual_pct=metrics["annual"],
        sharpe=metrics["sharpe"],
        max_drawdown_pct=metrics["dd"],
        return_pct=metrics["cumulative"],
        start_equity=seed,
        net_pnl=values[-1] - seed,
        days=n,
        vol_pct=metrics["vol"],
        dd_peak=days[j],
        dd_trough=days[i],
    )
    m.update(
        invested_days=len(live),
        mean_holdings=avg(day, "names"),
        mean_invested_names=avg(live, "names"),
        median_holdings=median(int(v["names"]) for v in day),
        max_holdings=int(peak(day, "names")),
        mean_effective=avg(live, "effective"),
        median_effective=median(float(v["effective"]) for v in live),
        mean_effective_all=avg(day, "effective"),
        mean_hhi=avg(live, "hhi"),
        stock_top1_pct=avg(live, "stock_top1"),
        stock_top3_pct=avg(live, "stock_top3"),
        stock_top1_all_pct=avg(day, "stock_top1"),
        stock_top3_all_pct=avg(day, "stock_top3"),
        top1_equity_pct=avg(day, "top1"),
        top3_equity_pct=avg(day, "top3"),
        max_top1_equity_pct=peak(day, "top1"),
        days_top1_gt50=sum(float(u["top1"]) > 50 for u in day),
        usage_pct=avg(day, "usage"),
        max_usage_pct=peak(day, "usage"),
        max_usage_day=max(day, key=lambda u: float(u["usage"]))["day"],
        mean_debt=avg(day, "debt"),
        max_debt=peak(day, "debt"),
        end_debt=float(day[-1]["debt"]),
        debt_days=sum(float(u["debt"]) > 1e-6 for u in day),
        min_equity=min(values),
    )
    buy = [r for r in data["orders"] if r["side"] == "BUY" and r["signal_time"] >= cut]
    opens = [r for r in data["orders"] if r["side"] == "BUY" and r["time"] >= cut]
    valid = [r for r in buy if r["status"] in ("REJECTED", "FILLED")]
    new = [r for r in data["positions"] if r["entry"] >= cut]
    attempts = [r for r in data["attempts"] if r["day"] >= cut]
    added = [r for r in attempts if int(r["filled"])]
    b = Counter(r["reason"] for r in buy)
    c = Counter(r["reason"] for r in attempts)
    actual = [r for r in data["legs"] if r["day"] >= cut]
    assert len(new) == sum(int(r["filled"]) > 0 for r in opens)
    assert len(actual) == len(new) + len(added)
    m.update(
        first_orders=len(buy),
        first_fills=len(new),
        cash_reject=b["insufficient_cash"],
        reject_pct=pct(b["insufficient_cash"], len(buy)),
        reject_valid_pct=pct(b["insufficient_cash"], len(valid)),
        reject_execution_pct=pct(
            sum(r["reason"] == "insufficient_cash" for r in opens), len(opens)
        ),
        first_partial=sum(int(r["partial"]) for r in new),
        first_partial_pct=pct(sum(int(r["partial"]) for r in new), len(new)),
        below_lot=b["risk_below_lot"],
        first_tiny=sum(float(r["weight"]) < 1 for r in new),
        add_attempts=len(attempts),
        add_fills=len(added),
        add_fill_pct=pct(len(added), len(attempts)),
        add_cash_reject=c["insufficient_cash"],
        add_reject_pct=pct(c["insufficient_cash"], len(attempts)),
        add_partial=c["cash_limited"],
        add_full=c["full"],
        add_value=total(added, "amount"),
        four_layers=sum(r["layer_count"] == "4" for r in new),
        commission=total([o for o in data["orders"] if o["time"] >= cut], "commission"),
    )
    assert not m["debt_days"]
    field = "pnl" if cut == "2017" else "post2021"
    held = [r for r in data["legs"] if not r["exit"] or r["exit"] >= cut]
    for level in range(1, 5):
        seg = [r for r in held if int(r["level"]) == level]
        fills = [r for r in seg if r["day"] >= cut]
        amount = total(seg, field)
        m["pp" + str(level)] = pct(amount, seed)
        tab["layers"].append(
            dict(
                **base,
                period=prefix,
                level=level,
                fills=len(fills),
                amount=total(fills, "amount"),
                net_pnl=amount,
                carry_net=total([r for r in seg if r["day"] < cut], field),
                contribution_pp=pct(amount, seed),
            )
        )
    m["add_pp"] = m["pp2"] + m["pp3"] + m["pp4"]
    m["add_pnl"] = total([r for r in held if r["level"] != "1"], field)
    close(m["return_pct"], m["pp1"] + m["add_pp"])
    close(m["net_pnl"], total(held, field))
    valid_rows = [r for r in data["sizing"] if r["date"] >= cut]
    filled = [r for r in valid_rows if int(r["shares"])]
    assert len(filled) == len(actual)
    peak_buy = max(filled, key=lambda x: float(x["position_pct"]))
    top = max(day, key=lambda x: float(x["top1"]))
    held_days = {d["day"] for d in live}
    attempted_days = {r["date"] for r in valid_rows}
    reject_days = {r["date"] for r in valid_rows if r["reason"] == "insufficient_cash"}
    high_cash = {r["day"] for r in day if float(r["usage"]) < 50}
    cap = base["cap_pct"]
    m.update(
        cash_pct=100 - m["usage_pct"],
        mean_cash=avg(day, "cash"),
        end_cash=float(day[-1]["cash"]),
        cash_over50_days=len(high_cash),
        cash_over50_no_valid_buys=len(high_cash - attempted_days),
        cash_over50_invested=len(high_cash & held_days),
        cash_rejection_days=len(reject_days),
        cash_on_reject_days_pct=100
        - avg([r for r in day if r["day"] in reject_days], "usage")
        if reject_days
        else None,
        max_top1_day=top["day"],
        max_top1_symbol=top["largest"],
        peak_at_buy_pct=float(peak_buy["position_pct"]),
        peak_buy_day=peak_buy["date"],
        peak_buy_symbol=peak_buy["symbol"],
        peak_buy_layer=peak_buy["layer"],
        days_over_4caps=sum(float(x["top1"]) > 4 * cap for x in day) if cap else None,
        valid_buys=len(valid_rows),
        filled_buys=len(filled),
        first_and_add_rejects=sum(
            r["reason"] == "insufficient_cash" for r in valid_rows
        ),
        mean_atr_pct=avg(filled, "atr_pct"),
        max_valid_atr_pct=peak(valid_rows, "atr_pct"),
        mean_risk_used_pct=avg(filled, "risk_pct"),
        max_risk_used_pct=peak(filled, "risk_pct"),
        mean_layer_pct=avg(filled, "value_pct"),
        max_layer_pct=peak(filled, "value_pct"),
        effective_risk_budget_used_pct=avg(filled, "risk_pct") * 100 / base["risk_pct"],
        plan_cap=sum(r["plan_limit"] == "capital" for r in valid_rows),
        plan_risk=sum(r["plan_limit"] == "risk" for r in valid_rows),
        actual_cap=sum(r["actual_limit"] == "capital" for r in filled),
        actual_risk=sum(r["actual_limit"] == "risk" for r in filled),
        cash_reduced=sum(r["actual_limit"] == "cash" for r in filled),
        lot_ties=sum(int(r["lot_tie"]) for r in valid_rows),
        signal_capped=sum(r["actual_limit"] == "signal" for r in valid_rows),
        adds_above_first=sum(
            r["side"] == "ADD" and int(r["shares"]) > int(r["first_filled"])
            for r in filled
        ),
        adds_above_orig=sum(
            r["side"] == "ADD" and int(r["shares"]) > int(r["original_signal_shares"])
            for r in filled
        ),
    )
    assert m["cash_reduced"] == m["first_partial"] + m["add_partial"]
    close(
        avg([dict(w=float(d["cash"]) / float(d["equity"]) * 100) for d in day], "w"),
        m["cash_pct"],
    )
    if cap:
        assert (
            m["max_layer_pct"] <= cap + 1e-8
            and m["max_risk_used_pct"] <= base["risk_pct"] + 1e-8
        )
    tab["summary"].append(m)
    print(
        tag,
        prefix,
        *(
            round(m[k], 4)
            for k in [
                "mean_holdings",
                "mean_effective",
                "stock_top1_pct",
                "usage_pct",
                "reject_pct",
                "add_fills",
                "annual_pct",
                "sharpe",
                "max_drawdown_pct",
                "max_top1_equity_pct",
                "mean_risk_used_pct",
                "plan_risk",
            ]
        ),
    )
    for selector in ["ALL", "BUY", "ADD"]:
        chosen = [r for r in valid_rows if selector == "ALL" or r["side"] == selector]
        for band in ["ALL", *BANDS]:
            rows = [r for r in chosen if band == "ALL" or r["atr_band"] == band]
            f = [r for r in rows if int(r["shares"])]
            limit = Counter(r["plan_limit"] for r in rows)
            source = Counter(r["actual_limit"] for r in f)
            result = dict(
                **base,
                period=prefix,
                side=selector,
                atr_band=band,
                eligible=len(rows),
                fills=len(f),
                plan_risk=limit["risk"],
                plan_capital=limit["capital"],
                plan_equal=limit["equal"],
                plan_original=limit["original"],
                same_lot=sum(int(r["lot_tie"]) for r in rows),
                signal_reduction=sum(r["actual_limit"] == "signal" for r in rows),
                reject_cash=sum(r["reason"] == "insufficient_cash" for r in rows),
                below_lot=sum(r["reason"] == "risk_below_lot" for r in rows),
                final_risk=source["risk"],
                final_capital=source["capital"],
                final_equal=source["equal"],
                final_original=source["original"],
                final_signal=source["signal"],
                final_cash=source["cash"],
                mean_layer_pct=avg(f, "value_pct") if f else None,
                mean_atr_pct=avg(f, "atr_pct") if f else None,
                mean_risk_used_pct=avg(f, "risk_pct") if f else None,
                amount=total(f, "amount"),
                pnl_from_period_buys=total(f, "pnl"),
                period_buys_pp=pct(total(f, "pnl"), seed),
            )
            assert len(f) + result["reject_cash"] + result["below_lot"] == len(rows)
            tab["constraints" if band == "ALL" else "atr_bands"].append(result)
    by_symbol = defaultdict(list)
    for r in held:
        by_symbol[r["symbol"]].append(r)
    for sym, rows in sorted(by_symbol.items()):
        tab["stocks"].append(
            dict(
                scheme=tag,
                period=prefix,
                symbol=sym,
                net_pnl=total(rows, field),
                pp=pct(total(rows, field), seed),
                add_pp=pct(total([r for r in rows if r["level"] != "1"], field), seed),
            )
        )


BANDS = ["[0,1)", "[1,2)", "[2,2.5)", "[2.5,10/3)", "[10/3,5)", "[5,10)", "[10,+inf)"]
TAGS = ["F0500L", "R050_C050", "R050_C025", "R050_C075", "R050_C100", "R025_C050"]


def main():
    out = args().run
    verified = {
        r["account"]: r
        for i in range(2)
        for r in json.loads((out / f"verified{i}.json").read_text())
    }
    assert set(verified) == set(TAGS)
    tab = defaultdict(list)
    daily_writer = None
    with gzip.open(
        out / "daily.csv.gz", "xt", newline="", encoding="utf-8-sig", compresslevel=3
    ) as f:
        for tag in TAGS:
            sub = out / "accounts" / tag
            data = {
                k: read(sub / (k + ".csv"))
                for k in ["daily", "legs", "positions", "attempts", "orders", "sizing"]
            }
            data["curve"] = read(sub / "equity_curve.csv")
            assert len(data["sizing"]) == verified[tag]["eligible_buys"]
            mapleg = {(r["day"], r["symbol"]): r for r in data["legs"]}
            assert len(mapleg) == verified[tag]["buy_fills"] == len(data["legs"])
            eqs = {r["time"][:10]: float(r["equity"]) for r in data["curve"]}
            for r in data["sizing"]:
                # Re-evaluate using recorded engine equity and raw share limits once more.
                e = eqs[r["equity_day"]]
                close(float(r["E"]), e)
                n = float(r["N"])
                price = float(r["P"])
                qty = int(r["shares"])
                params = meta(tag)
                if params["cap_pct"] is not None:
                    risk = e * (params["risk_pct"] / 100) / (2 * n)
                    values = e * (params["cap_pct"] / 100) / price
                    upper = min(risk, values)
                    if r["side"] == "BUY":
                        upper = min(upper, int(r["original_signal_shares"]))
                    assert int(upper / 100) * 100 == int(r["target"])
                    assert int(r["risk_shares"]) == int(risk / 100) * 100
                    assert int(r["capital_shares"]) == int(values / 100) * 100
                assert qty == min(int(r["cash_shares"]), int(r["target"]))
                r.update(
                    atr_band=BANDS[
                        bisect_right([1, 2, 2.5, 10 / 3, 5, 10], float(r["atr_pct"]))
                    ],
                    pnl="",
                    exit="",
                    post2021="",
                )
                if qty:
                    leg = mapleg.pop((r["date"], r["symbol"]))
                    assert (leg["level"], leg["qty"], leg["entry"]) == (
                        r["layer"],
                        r["shares"],
                        r["first_date"],
                    )
                    close(float(leg["price"]), price)
                    close(float(leg["stop"]), float(r["stop"]))
                    r.update(pnl=leg["pnl"], exit=leg["exit"], post2021=leg["post2021"])
                    if r["side"] == "ADD":
                        tab["add_fills"].append(
                            {
                                k: r[k]
                                for k in ["scheme", "date", "symbol", "layer", "shares"]
                            }
                        )
                tab["buy_sizing"].append(r)
            assert not mapleg
            for r in data["daily"]:
                x = dict(scheme=tag, **{k: v for k, v in r.items() if k != "account"})
                if daily_writer is None:
                    daily_writer = csv.DictWriter(f, fieldnames=list(x))
                    daily_writer.writeheader()
                daily_writer.writerow(x)
            for label, year in [("full", "2017"), ("2022+", "2022")]:
                summary(tag, label, year, data, tab)
    for k, records in tab.items():
        save(out / (k + ".csv"), records)
    print("Total actual adds", len(tab["add_fills"]))


if __name__ == "__main__":
    main()
