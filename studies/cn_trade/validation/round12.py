"""Account summaries, diagnostics on tail trades and locked Dual entries."""

from collections import defaultdict
from math import fsum, ceil
from pathlib import Path
from statistics import mean
import sys
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round12 import verify
from studies.cn_trade.validation.audit_round10 import equal
from studies.cn_trade.validation.round1 import rows, save, metrics, START
from studies.cn_trade.validation.stability_round4 import sample_scores


def group(run, name):
    out = defaultdict(list)
    for r in rows(run / (name + ".csv")):
        out[r["case"]].append(r)
    return out


def total(records, k):
    return fsum(float(r[k]) for r in records)


def report(key, tag, days, orders, lots, positions, actions):
    rule, mode = key.split("_")
    cut = "2017-01-03" if tag == "all" else "2022-01-04"
    dates = [r["date"] for r in days]
    i = dates.index(cut)
    assert not i or dates[i - 1] == "2021-12-31"
    nav = np.array([float(START)] + [float(r["equity"]) for r in days])[i:]
    perf = metrics(nav, dates[i:])
    day = days[i:]
    pnl = perf["closing"] - perf["opening"]

    def period(table):
        return total(table, "net") - (total(table, "pre") if i else 0)

    equal(period(positions), pnl, 0.0001)
    equal(period(lots), pnl, 0.0001)
    firsts = {
        (r["symbol"], r["entry"]): r
        for r in orders
        if r["layer"] == "1" and int(r["shares"])
    }
    trades = [r for r in positions if r["exit"] >= cut]
    size = ceil(len(trades) * 0.05)

    def scaled(r):
        return float(r["net"]) / float(firsts[r["symbol"], r["entry"]]["signal_equity"])

    bottom = sorted(trades, key=scaled)[:size]
    top = sorted(trades, key=lambda r: float(r["net"]), reverse=True)[:size]
    tail = [
        dict(period=tag, side=side, net_over_entry_nav=scaled(t), **t)
        for side, sample in (("bottom", bottom), ("top", top))
        for t in sample
    ]
    attempts = [r for r in orders if r["date"] >= cut]
    fills = [r for r in attempts if int(r["shares"])]
    adds = [r for r in fills if r["layer"] != "1"]
    sells = [r for r in lots if r["exit"] >= cut]
    partial = [r for r in sells if r["partial"] == "True"]
    first_legs = [r for r in lots if r["layer"] == "1"]
    assert len(firsts) == len(first_legs) == len(positions)
    assert len(fills) == sum(x["buy"] >= cut for x in lots)
    assert all(int(x["shares"]) % 100 == 0 for x in fills)
    buys = fsum(int(x["shares"]) * float(x["price"]) for x in fills)
    exits = fsum(int(x["shares"]) * float(x["price"]) for x in sells)
    fees = total(fills, "commission") + total(sells, "commission")
    equal(fees, (buys + exits) * 0.0005)
    slip = buys * 0.0005 / 1.0005 + exits * 0.0005 / 0.9995
    dividends = [x for x in actions if x["day"] >= cut and x["kind"] == "ex"]
    if not i:
        equal(total(dividends, "dividend"), total(lots, "dividend"))
    if mode != "C":
        for x in fills:
            notional = float(x["price"]) * int(x["shares"])
            risk = 2 * float(x["N"]) * int(x["shares"])
            assert (
                notional <= float(x["E"]) * 0.05 + 1e-6
                and risk <= float(x["E"]) * 0.005 + 1e-6
            )

    def avg(k):
        return mean(float(r[k]) for r in day)

    data = dict(
        case=key,
        period=tag,
        start=dates[i],
        end=dates[-1],
        **perf,
        positions_avg=avg("positions"),
        effective_avg=avg("effective"),
        usage=avg("usage"),
        top3_avg=avg("top3"),
        peak_weight=max(float(r["largest"]) for r in day),
        buys=len(fills) - len(adds),
        adds=len(adds),
        closed=len(trades),
        add_net=period(lots) - period(first_legs),
        first_net=period(first_legs),
        commission=fees,
        slippage=slip,
        dividend=total(dividends, "dividend"),
        events=len(dividends),
        sell_legs=len(sells),
        partial_legs=len(partial),
        partial_days=len({(r["symbol"], r["exit"]) for r in partial}),
        cash_reject=sum(r["status"] == "no_cash" for r in attempts),
        cash_partial=sum(r["status"] == "partial" for r in fills),
        cash_bind=sum(r["binding"] == "cash" for r in fills),
        risk_bind=sum(r["binding"] == "risk" for r in fills),
        funding_bind=sum(r["binding"] == "funding" for r in fills),
        first_bind=sum(r["binding"] == "first_cap" for r in fills),
        funding_tighter=sum(float(r["atr_pct"]) < 0.05 for r in fills),
        risk_tighter=sum(float(r["atr_pct"]) > 0.05 for r in fills),
        over_request=sum(int(r["shares"]) > int(r["first_cap"]) for r in adds),
        over_first=sum(int(r["shares"]) > int(r["first_filled"]) for r in adds),
        atr_median=np.median([float(r["atr_pct"]) for r in fills]),
        risk_mean=mean(
            int(r["shares"]) * float(r["N"]) * 2 / float(r["E"]) for r in fills
        ),
        weight_mean=mean(
            int(r["shares"]) * float(r["price"]) / float(r["E"]) for r in fills
        ),
        winners=sum(int(x["big"]) for x in trades),
        tail_n=size,
        worst_trade=scaled(bottom[0]),
        worst5_avg=mean(scaled(x) for x in bottom),
        worst5_net=total(bottom, "net"),
        top5_net=total(top, "net"),
        best_net=float(top[0]["net"]),
        closed_net=total(trades, "net"),
    )
    assert sum(data[k + "_bind"] for k in ("cash", "risk", "funding", "first")) == len(
        fills
    )
    return data, tail, np.diff(nav) / nav[:-1]


def bridge(rule, tag, fixed, results):
    dual = results["Dual"]
    layer = results["Layer"]
    subset = [r for r in fixed if r["exit_rule"] == rule]
    post = tag == "post"
    changed = [r for r in subset if r["early"] == "1"]
    counted = [r for r in changed if not post or r["dual_exit"] >= "2022"]
    big = [r for r in counted if r["big"] == "1"]
    field = "post_delta" if post else "delta"
    amount = total(changed, field)
    first = total(changed, "post_first" if post else "first_delta")
    top = max(changed, key=lambda r: abs(float(r[field])))
    pnl_gap = layer["closing"] - layer["opening"] - dual["closing"] + dual["opening"]
    equal(amount, total(subset, field), 0.0001)
    return dict(
        exit_rule=rule,
        period=tag,
        early=len(counted),
        improved=sum(float(x["delta"]) > 0 for x in counted),
        big=len(big),
        missed_big=sum(int(x["lost_big"]) for x in big),
        open_ended=sum(not x["layer_exit"] for x in counted),
        fixed_gain=amount,
        first_gain=first,
        add_gain=amount - first,
        big_gain=total([x for x in changed if x["big"] == "1"], field),
        other_path=pnl_gap - amount,
        pnl_delta=pnl_gap,
        top_symbol=top["symbol"],
        top_entry=top["entry"],
        top_change=top[field],
        without_top=amount - float(top[field]),
        return_delta=layer["total"] - dual["total"],
        fixed_over_dual=amount / dual["opening"],
    )


def main(run):
    verify(run)
    snap(
        run,
        "validation/round12.py",
        "validation/stability_round4.py",
        "strategies/round3.py",
        "strategies/round4.py",
    )
    sources = [
        group(run, k) for k in ("daily", "buy_orders", "lots", "positions", "actions")
    ]
    fixed = rows(run / "fixed.csv")
    summary = []
    tails = []
    bridges = []
    contrasts = []
    for rule in ("S0", "F10"):
        for tag in ("all", "post"):
            stats = {}
            matrix = []
            groups = ["C", "Dual", "Layer"]
            for g in groups:
                key = rule + "_" + g
                row, tail, series = report(key, tag, *(x[key] for x in sources))
                stats[g] = row
                summary.append(row)
                tails.extend(tail)
                matrix.append(series)
            scores = sample_scores(
                np.column_stack(matrix), 60, dict(draws=5000, seed=20261220)
            )
            for a, b in (("Dual", "C"), ("Layer", "Dual"), ("Layer", "C")):
                low, high = np.quantile(
                    scores[:, groups.index(a)] - scores[:, groups.index(b)],
                    [0.025, 0.975],
                )
                contrasts.append(
                    dict(
                        case=rule + "_" + a,
                        base=rule + "_" + b,
                        period=tag,
                        **{
                            k: stats[a][k] - stats[b][k]
                            for k in (
                                "annual",
                                "sharpe",
                                "drawdown",
                                "usage",
                                "effective_avg",
                                "worst5_avg",
                            )
                        },
                        low=low,
                        high=high,
                    )
                )
            bridges.append(bridge(rule, tag, fixed, stats))
    save(run / "summary.csv", summary)
    save(run / "tails.csv", tails)
    save(run / "attribution.csv", bridges)
    save(run / "contrasts.csv", contrasts)
    print(
        len(summary),
        "summaries",
        len(bridges),
        "paired bridges",
        len(tails),
        "tail observations",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
