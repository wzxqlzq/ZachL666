"""Summarize paired daily exposure, debt, per-layer P&L and equity differences in small batches."""

import csv
import gzip
from collections import Counter, defaultdict
from math import fsum, sqrt
from statistics import mean, median, stdev

import numpy as np
from common import args, close, read, save
from metrics import perf


def meta(k):
    return dict(
        scheme=k,
        cash_mode="finite" if k[0] == "F" else "credit",
        risk_pct=int(k[1:5]) / 1000,
        ladder=int(k[-1] == "L"),
    )


def avg(rows, key):
    return mean(float(r[key]) for r in rows) if rows else 0.0


def total(rows, key):
    return fsum(float(r[key]) for r in rows)


def peak(rows, key):
    return max(float(r[key]) for r in rows)


def pct(a, b):
    return 100 * a / b if b else 0.0


def summary(tag, prefix, cut, data, tab, stock):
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
    if tag[0] == "U":
        assert not (
            m["first_partial"]
            or m["cash_reject"]
            or m["add_cash_reject"]
            or m["add_partial"]
        )
    else:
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
    buckets = defaultdict(list)
    for r in held:
        buckets[r["symbol"]].append(r)
    stock[tag, prefix] = {}
    for sym, items in sorted(buckets.items()):
        pp = pct(total(items, field), seed)
        a = pct(total([r for r in items if r["level"] != "1"], field), seed)
        stock[tag, prefix][sym] = [pp, a, items[0]["name"]]
    tab["summary"].append(m)
    print(
        tag,
        prefix,
        *[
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
            ]
        ],
        flush=True,
    )


def matched_credit(out, tab):
    # Compare the same stock and first opening without selecting different paths ex ante.
    for tag in ["U0500L", "U0250L"]:
        ref = tag[:-1] + "0"

        def closed(name):
            return {
                (r["symbol"], r["entry"]): r
                for r in read(out / "accounts" / name / "positions.csv")
                if r["exit"]
            }

        left, right = closed(tag), closed(ref)
        common = []
        for key in sorted(left.keys() & right.keys()):
            x, y = left[key], right[key]
            close(float(x["price"]), float(y["price"]))
            if int(x["layer_count"]) == 1:
                continue
            cost = float(x["first_cost"]) * 1.0005
            control = pct(float(y["net"]), float(y["first_cost"]) * 1.0005)
            first = pct(float(x["first_pnl"]), cost)
            extra = pct(float(x["add_pnl"]), cost)
            ret = pct(
                float(x["net"]),
                1.0005 * (float(x["first_cost"]) + float(x["add_cost"])),
            )
            close(ret, float(x["net_pct"]))
            close(control, float(y["net_pct"]))
            common.append(
                dict(
                    scheme=tag,
                    control=ref,
                    symbol=x["symbol"],
                    name=x["name"],
                    entry=x["entry"],
                    exit=x["exit"],
                    control_exit=y["exit"],
                    layers=x["layer_count"],
                    control_pct=control,
                    first_only_pct=first,
                    extra_per_first=extra,
                    all_per_first=first + extra,
                    delta_per_first=first + extra - control,
                    all_per_total=ret,
                    delta_per_total=ret - control,
                )
            )
        tab["matched_credit"] += common
        for period, cut in [("full", "2017"), ("2022+", "2022")]:
            sub = [x for x in common if x["entry"] >= cut]
            tab["credit_diagnostic"].append(
                dict(
                    scheme=tag,
                    control=ref,
                    period=period,
                    paired_closed=sum(k[1] >= cut for k in left.keys() & right.keys()),
                    paired_added=len(sub),
                    exited_sooner=sum(x["exit"] < x["control_exit"] for x in sub),
                    improved_per_first=sum(x["delta_per_first"] > 1e-8 for x in sub),
                    improved_per_total=sum(x["delta_per_total"] > 1e-8 for x in sub),
                    avg_control_pct=avg(sub, "control_pct"),
                    avg_first_only=avg(sub, "first_only_pct"),
                    avg_extra_per_first=avg(sub, "extra_per_first"),
                    avg_per_first=avg(sub, "all_per_first"),
                    avg_per_total=avg(sub, "all_per_total"),
                    median_delta_per_first=median(x["delta_per_first"] for x in sub),
                    median_delta_per_total=median(x["delta_per_total"] for x in sub),
                )
            )


def main():
    out = args().run
    tags = [
        f"{cash}{r:04d}{s}"
        for cash, risks in [("F", [1000, 750, 500, 350, 250, 125]), ("U", [500, 250])]
        for r in risks
        for s in ["0", "L"]
    ]
    assert all((out / f"verified{i}.json").exists() for i in range(4))
    tab = defaultdict(list)
    stock = {}
    writer = None
    with gzip.open(
        out / "daily.csv.gz", "xt", encoding="utf-8-sig", newline="", compresslevel=3
    ) as dest:
        for tag in tags:
            sub = out / "accounts" / tag
            data = {
                k: read(sub / (k + ".csv"))
                for k in ["legs", "positions", "daily", "orders"]
            }
            data["curve"] = read(sub / "equity_curve.csv")
            data["attempts"] = read(sub / "attempts.csv") if tag.endswith("L") else []
            for day in data["daily"]:
                r = {**meta(tag), **{k: v for k, v in day.items() if k != "account"}}
                if writer is None:
                    writer = csv.DictWriter(dest, fieldnames=list(r))
                    writer.writeheader()
                writer.writerow(r)
            for prefix, cut in [("full", "2017"), ("2022+", "2022")]:
                summary(tag, prefix, cut, data, tab, stock)
            legs = {
                (r["day"], r["symbol"]): r for r in data["legs"] if int(r["level"]) >= 2
            }
            added = []
            for a in data["attempts"]:
                if not int(a["filled"]):
                    continue
                t = legs.pop((a["day"], a["symbol"]))
                assert (t["level"], t["qty"], t["entry"]) == (
                    a["layer"],
                    a["filled"],
                    a["entry"],
                )
                close(float(t["price"]), float(a["fill_price"]))
                row = dict(
                    scheme=tag,
                    date=a["day"],
                    symbol=a["symbol"],
                    layer=a["layer"],
                    shares=a["filled"],
                )
                tab["fills"].append(row)
                added.append((a["day"], a["symbol"], int(a["filled"])))
                tab["additions"].append(
                    dict(
                        **row,
                        **{k: v for k, v in meta(tag).items() if k != "scheme"},
                        name=t["name"],
                        entry=a["entry"],
                        signal=a["signal"],
                        requested=a["requested"],
                        N=a["N"],
                        threshold=a["threshold"],
                        price=a["fill_price"],
                        new_stop=a["stop"],
                        cash_before=a["cash_before"],
                        cash_after=a["cash_after"],
                        commission=a["commission"],
                        amount=a["amount"],
                        exit=t["exit"],
                        pnl=t["pnl"],
                        post2021=t["post2021"],
                    )
                )
            assert not legs
            assert added == sorted(
                (o["time"][:10], o["symbol"], int(o["filled"]))
                for o in data["orders"]
                if o["side"] == "ADD" and int(o["filled"])
            )
            del data
    by = {(r["scheme"], r["period"]): r for r in tab["summary"]}
    for tag in tags[1::2]:
        ref = tag[:-1] + "0"
        for period in ["full", "2022+"]:
            u, v = by[tag, period], by[ref, period]
            part = dict(scheme=tag, control=ref, period=period)
            for key in [
                "annual_pct",
                "sharpe",
                "max_drawdown_pct",
                "return_pct",
                "pp1",
                "add_pp",
                "usage_pct",
                "mean_holdings",
                "mean_effective",
                "stock_top1_pct",
                "stock_top3_pct",
                "reject_pct",
                "net_pnl",
            ]:
                part["delta_" + key] = u[key] - v[key]
            close(part["delta_return_pct"], part["delta_pp1"] + part["delta_add_pp"])
            tab["pairs"].append(part)
            x, y = stock[tag, period], stock[ref, period]
            changes = []
            for s in x.keys() | y.keys():
                p, a, n = x.get(s, [0, 0, ""])
                b, _, n2 = y.get(s, [0, 0, ""])
                changes.append(
                    dict(
                        scheme=tag,
                        control=ref,
                        period=period,
                        symbol=s,
                        name=n or n2,
                        delta_pp=p - b,
                        add_pp=a,
                        first_delta_pp=p - b - a,
                    )
                )
            close(total(changes, "delta_pp"), part["delta_return_pct"])
            tab["stocks"] += sorted(
                changes, key=lambda z: (-abs(z["delta_pp"]), z["symbol"])
            )
    matched_credit(out, tab)
    for name, records in tab.items():
        save(out / (name + ".csv"), records)


if __name__ == "__main__":
    main()
