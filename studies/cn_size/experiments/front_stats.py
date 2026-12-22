"""Paired performance, risk utilization, and tail attribution. All rates are decimal fractions."""

import json
from collections import defaultdict
from math import ceil, fsum, sqrt
from statistics import mean, stdev

import numpy as np
from common import args, close, save
from front_common import PARTS, TAGS, loadgz, savegz


def ratio(a, b):
    return a / b if b else 0.0


def avg(rows, key):
    return mean(float(x[key]) for x in rows)


def perf(v):
    ret = np.diff(v) / v[:-1]
    dd = v / np.maximum.accumulate(v) - 1
    return dict(
        opening=v[0],
        closing=v[-1],
        annual=(v[-1] / v[0]) ** (252 / len(ret)) - 1,
        sharpe=ratio(ret.mean() * sqrt(252), ret.std(ddof=1)),
        drawdown=dd.min(),
    )


def rolls(eq, n):
    x = np.lib.stride_tricks.sliding_window_view(eq, n + 1)
    r = np.diff(eq) / eq[:-1]
    w = np.lib.stride_tricks.sliding_window_view(r, n)
    sd = w.std(axis=1, ddof=1)
    sh = np.divide(
        w.mean(axis=1) * np.sqrt(252), sd, out=np.zeros_like(sd), where=sd > 0
    )
    draw = min(
        (b / np.maximum.accumulate(b, axis=1) - 1).min() for b in np.array_split(x, 20)
    )
    return dict(
        windows=len(x),
        positive=float(np.mean(x[:, -1] > x[:, 0])),
        q10=np.quantile(sh, 0.1),
        median=np.median(sh),
        worst_drawdown=draw,
        min_return=(x[:, -1] / x[:, 0] - 1).min(),
    )


def account(out, scheme, tab, holdings):
    sub = out / scheme
    days = loadgz(sub / "daily.csv.gz")
    logs = loadgz(sub / "orders.csv.gz")
    legs = loadgz(sub / "layers.csv.gz")
    expired = json.loads((sub / "expired.json").read_text())
    assert len(days) == 2417
    eq = np.array([1e7] + [float(x["equity"]) for x in days])
    start = next(i for i, d in enumerate(days) if d["day"] >= "2022")
    assert len(days) - start == 1200 and days[start - 1]["day"] == "2021-12-31"
    yy = defaultdict(list)
    for i, row in enumerate(days):
        yy[row["day"][:4]].append(i)
    for y, ix in yy.items():
        v = eq[ix[0] : ix[-1] + 2]
        tab["yearly"].append(
            dict(scheme=scheme, year=y, days=len(ix), total=v[-1] / v[0] - 1, **perf(v))
        )
    listed = []
    for z in legs:
        if int(z["layer"]) > 1:
            listed.append(
                dict(
                    scheme=scheme,
                    **{k: z[k] for k in ["date", "symbol", "layer", "shares"]},
                )
            )
    assert [(r["date"], r["symbol"], r["layer"], r["shares"]) for r in listed] == [
        (r["date"], r["symbol"], r["layer"], r["shares"])
        for r in logs
        if r["side"] == "ADD" and int(r["shares"])
    ]
    tab["add_fills"].extend(listed)
    for period, cut, field in [("all", 0, "pnl"), ("post", start, "post")]:
        key = dict(scheme=scheme, period=period)
        sample = days[cut:]
        dt = sample[0]["day"]
        eqs = eq[cut:]
        base = eqs[0]
        rates = np.diff(eqs) / eqs[:-1]
        result = perf(eqs)
        tab["summary"].append({**key, **result})
        close(mean(rates) * sqrt(252) / stdev(rates), result["sharpe"])
        dailydd = eqs / np.maximum.accumulate(eqs) - 1
        trough = int(np.argmin(dailydd))
        high = int(np.argmax(eqs[: trough + 1]))
        dates = [days[cut - 1]["day"] if cut else "initial"] + [
            r["day"] for r in sample
        ]
        for n in (252, 504):
            tab["rolling"].append(dict(**key, window=n, **rolls(eqs, n)))
        orders = [r for r in logs if r["date"] >= dt]
        fresh = [r for r in logs if r["side"] == "BUY" and r["signal"] >= dt]
        add = [r for r in orders if r["side"] == "ADD"]
        raw = [r for r in orders if r["side"] == "BUY" and int(r["shares"])]
        buys = [r for r in orders if r["side"] != "SELL" and int(r["shares"])]
        reduced = [r for r in orders if r["reason"] == "layer_stop"]
        entries = [r for r in legs if r["date"] >= dt]
        first = [r for r in entries if r["layer"] == "1"]
        assert len(buys) == len(entries) and len(first) == len(raw)
        risk = [2 * float(r["N"]) * int(r["shares"]) / float(r["E"]) for r in first]
        investment = [
            float(r["price"]) * int(r["shares"]) / float(r["E"]) for r in first
        ]
        live = [r for r in sample if int(r["names"])]
        existing = [r for r in legs if not r["exit"] or r["exit"] >= dt]
        grouped = defaultdict(list)
        for r in existing:
            grouped[r["symbol"], r["entry"]].append(r)
        basket = {}
        bystock = defaultdict(float)
        for (s, d), rows in grouped.items():
            gain = fsum(float(r[field]) for r in rows)
            added = fsum(float(r[field]) for r in rows if r["layer"] != "1")
            item = dict(
                **key,
                symbol=s,
                entry=d,
                exit=rows[0]["exit"],
                ret=gain / base,
                first=(gain - added) / base,
                additional=added / base,
                layers=len(rows),
                early=int(any(r["reason"] == "layer_stop" for r in rows)),
                net=gain,
            )
            basket[s, d] = item
            bystock[s] += gain / base
        holdings[scheme, period] = basket
        ordered = sorted(basket.values(), key=lambda r: r["ret"])
        k = ceil(0.05 * len(ordered))
        for idx, r in enumerate(ordered):
            r["bucket"] = (
                "worst" if idx < k else "best" if idx >= len(ordered) - k else "middle"
            )
            tab["positions"].append(r)
        values = [r["ret"] for r in ordered]
        total = (eqs[-1] - base) / base
        close(fsum(values), total)
        pos = fsum(x for x in values if x > 0)
        loss = fsum(x for x in values if x < 0)
        worst = fsum(values[:k])
        best = fsum(values[-k:])
        top = fsum(values[-5:])
        tab["tails"].append(
            dict(
                **key,
                trades=len(values),
                tail_n=k,
                winning=sum(x > 0 for x in values),
                win_rate=sum(x > 0 for x in values) / len(values),
                profit=pos,
                loss=loss,
                profit_factor=-pos / loss,
                worst5=worst,
                best5=best,
                middle=total - best - worst,
                ex_best5=total - best,
                total=total,
                ex_top1=total - values[-1],
                ex_top5=total - top,
                ex_top_symbol=total - max(bystock.values()),
                biggest=ordered[-1]["symbol"],
                biggest_day=ordered[-1]["entry"],
                biggest_share=values[-1],
                worst_symbol=ordered[0]["symbol"],
                worst_entry=ordered[0]["entry"],
                worst_share=values[0],
                daily_es5=np.sort(rates)[: ceil(0.05 * len(rates))].mean(),
                peak=dates[high],
                trough=dates[trough],
            )
        )
        for level in range(1, len(PARTS[scheme[1]]) + 1):
            subset = [r for r in existing if int(r["layer"]) == level]
            fills = [r for r in subset if r["date"] >= dt]
            tab["levels"].append(
                dict(
                    **key,
                    layer=level,
                    fills=len(fills),
                    net=fsum(float(r[field]) for r in subset),
                    contribution=fsum(float(r[field]) for r in subset) / base,
                    value=fsum(float(r["price"]) * int(r["shares"]) for r in fills),
                    budget=PARTS[scheme[1]][level - 1] / 2000,
                    actual_risk=mean(
                        [
                            2 * float(r["N"]) * int(r["shares"]) / float(r["E"])
                            for r in fills
                        ]
                        or [0.0]
                    ),
                )
            )
        reject = sum(r["reason"] == "insufficient_cash" for r in fresh)
        refuse = sum(r["reason"] == "insufficient_cash" for r in add)
        free = len(fresh) + sum(r["side"] == "BUY" for r in expired.values())
        tail = sorted(sample, key=lambda v: float(v["top_eq"]))[-1]
        tab["exposure"].append(
            dict(
                **key,
                days=len(sample),
                first_cap=PARTS[scheme[1]][0] / 100,
                nominal=PARTS[scheme[1]][0] / 2000,
                first_risk=mean(risk),
                first_risk_prev=mean(
                    2 * float(r["N"]) * int(r["shares"]) / float(r["previous"])
                    for r in first
                ),
                risk_use=mean(risk) * 2000 / PARTS[scheme[1]][0],
                first_weight=mean(investment),
                first_cap_bound=sum(
                    float(r["N"]) / float(r["price"]) < 0.025 for r in first
                ),
                first_risk_bound=sum(
                    float(r["N"]) / float(r["price"]) >= 0.025 for r in first
                ),
                first_orders=free,
                first_fills=len(first),
                first_reject=reject,
                reject_rate=reject / free,
                first_partial=sum(r["reason"] == "cash_limited" for r in raw),
                adds=len(entries) - len(first),
                add_orders=len(add),
                add_reject=refuse,
                add_reject_rate=ratio(refuse, len(add)),
                reductions=len(reduced),
                partial_names=len({(r["entry"], r["symbol"]) for r in reduced}),
                usage=avg(sample, "usage"),
                cash_ratio=1 - avg(sample, "usage"),
                cash=avg(sample, "cash"),
                names=avg(sample, "names"),
                effective=avg(live, "effective"),
                top1=avg(live, "top1"),
                top3=avg(live, "top3"),
                peak_name=float(tail["top_eq"]),
                peak_symbol=tail["largest"],
                peak_date=tail["day"],
                fees=fsum(float(r["fee"]) for r in orders),
                first_contribution=fsum(r["first"] for r in ordered),
                add_contribution=fsum(r["additional"] for r in ordered),
                total=total,
            )
        )
        print(
            scheme,
            period,
            *(
                round(x, 5)
                for x in [
                    result["annual"],
                    result["sharpe"],
                    result["drawdown"],
                    mean(risk),
                    avg(sample, "usage"),
                    worst,
                    total - top,
                ]
            ),
        )


def compare(tab, holdings):
    for period in ["all", "post"]:
        rows = {r["scheme"]: r for r in tab["summary"] if r["period"] == period}
        tails = {r["scheme"]: r for r in tab["tails"] if r["period"] == period}
        for a, b in [("L" + t, "U" + t) for t in "ETHKB"] + [
            ("US", "UB"),
            ("US", "LB"),
            ("US", "UE"),
            ("LB", "LE"),
            ("UB", "UE"),
        ]:
            left = holdings[a, period]
            right = holdings[b, period]
            joint = sorted(left.keys() & right.keys())
            only_l = sorted(left.keys() - right.keys())
            only_r = sorted(right.keys() - left.keys())
            delta = tails[a]["total"] - tails[b]["total"]
            same = fsum(left[k]["ret"] - right[k]["ret"] for k in joint)
            size = fsum(left[k]["first"] - right[k]["first"] for k in joint)
            unique = fsum(left[k]["ret"] for k in only_l) - fsum(
                right[k]["ret"] for k in only_r
            )
            close(delta, same + unique)
            tab["paired"].append(
                dict(
                    scheme=a,
                    reference=b,
                    period=period,
                    common=len(joint),
                    only_left=len(only_l),
                    only_right=len(only_r),
                    sharpe_diff=rows[a]["sharpe"] - rows[b]["sharpe"],
                    dd_diff=rows[a]["drawdown"] - rows[b]["drawdown"],
                    total_diff=delta,
                    gross_win_diff=tails[a]["profit"] - tails[b]["profit"],
                    gross_loss_diff=tails[a]["loss"] - tails[b]["loss"],
                    worst5_diff=tails[a]["worst5"] - tails[b]["worst5"],
                    best5_diff=tails[a]["best5"] - tails[b]["best5"],
                    middle_diff=tails[a]["middle"] - tails[b]["middle"],
                    ex_top5_diff=tails[a]["ex_top5"] - tails[b]["ex_top5"],
                    common_diff=same,
                    common_first=size,
                    common_add=same - size,
                    unique_diff=unique,
                )
            )
        if period == "all":
            ordered = sorted(
                (x for x in rows.values() if x["drawdown"] >= -0.3),
                key=lambda x: -x["sharpe"],
            )
            for i, r in enumerate(ordered, 1):
                tab["ranking"].append(dict(rank=i, **r))


def main():
    a = args()
    out = a.run
    audits = sum(
        (json.loads((out / f"verified{i}.json").read_text()) for i in range(3)), []
    )
    assert [t["scheme"] for t in audits] == list(TAGS)
    tab = defaultdict(list)
    holdings = {}
    for tag in TAGS:
        account(out, tag, tab, holdings)
    compare(tab, holdings)
    assert len(tab["add_fills"]) == sum(t["added"] for t in audits)
    for name, table in tab.items():
        if name == "positions":
            savegz(out / "positions.csv.gz", table)
        else:
            save(out / (name + ".csv"), table)
    print(len(tab["add_fills"]), "new layers")


if __name__ == "__main__":
    main()
