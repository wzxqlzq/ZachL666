"""Separate principal, stop-only and locked-quantity outcomes."""

from math import fsum, ceil
from pathlib import Path
from statistics import mean
import sys
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round14 import (
    SCHEMES,
    EXITS,
    verify,
    read_gz,
    DIAGNOSTICS,
    BASE,
    terms,
)
from studies.cn_trade.validation.audit_round10 import equal
from studies.cn_trade.validation.round1 import save, metrics, START, rows
from studies.cn_trade.validation.stability_round4 import sample_scores, sr


def total(records, k):
    return fsum(float(r[k]) for r in records)


def report(key, tag, days, orders, lots, positions, actions):
    rule, scheme = key.split("_")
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
    for x in fills:
        notional = float(x["price"]) * int(x["shares"])
        risk = int(x["denom"]) * float(x["N"]) * int(x["shares"])
        assert notional <= float(x["E"]) * float(x["capital"]) + 1e-6
        assert risk <= float(x["E"]) * float(x["risk"]) + 1e-6
    assert all(x["layer"] == "2" for x in adds)

    def notional(x):
        return float(x["price"]) * int(x["shares"])

    tickets = [
        (notional(x) + notional(firsts[x["symbol"], x["entry"]])) / float(x["origin"])
        for x in adds
    ]
    c1, c2, r1, r2, k1, k2 = terms(scheme)
    assert max(tickets, default=0) <= c1 + c2 + 1e-10
    first_orders = [x for x in fills if x["layer"] == "1"]

    def avg(k):
        return mean(float(r[k]) for r in day)

    data = dict(
        scheme=scheme,
        period=tag,
        exit=rule,
        key=key,
        c1=c1,
        c2=c2,
        r1=r1,
        r2=r2,
        k1=k1,
        k2=k2,
        over20=sum(v > 0.2 + 1e-10 for v in tickets),
        max_cost_ratio=max(tickets, default=0),
        added_weight=mean(notional(x) / float(x["E"]) for x in adds) if adds else 0,
        first_weight=mean(
            float(x["price"]) * int(x["shares"]) / float(x["E"]) for x in first_orders
        ),
        first_risk=mean(
            float(x["N"]) * int(x["k"]) * int(x["shares"]) / float(x["E"])
            for x in first_orders
        ),
        adds_low_origin=sum(float(x["origin"]) < float(x["prior"]) for x in adds),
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
        funding_tighter=sum(
            float(r["atr_pct"])
            < float(r["risk"]) / int(r["denom"]) / float(r["capital"])
            for r in fills
        ),
        risk_tighter=sum(
            float(r["atr_pct"])
            > float(r["risk"]) / int(r["denom"]) / float(r["capital"])
            for r in fills
        ),
        over_request=sum(int(r["shares"]) > int(r["first_cap"]) for r in adds),
        over_first=sum(int(r["shares"]) > int(r["first_filled"]) for r in adds),
        atr_median=np.median([float(r["atr_pct"]) for r in fills]),
        risk_mean=mean(
            int(r["shares"]) * float(r["N"]) * int(r["k"]) / float(r["E"])
            for r in fills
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


def attribution(rule, tag, paired, stats):
    base = stats[BASE]

    def profit(a):
        return a["closing"] - a["opening"]

    for name, main in DIAGNOSTICS.items():
        target = stats[main]
        diag = stats[name]
        z = [x for x in paired if x["scheme"] == main]
        amounts = [x for x in z if x["moved"] == "1"]
        field = "delta" if tag == "all" else "post_delta"
        amount = total(z, field)
        locked_first = total([x for x in z if x["layer"] == "1"], field)
        equal(amount, total(amounts, field), 1e-5)
        moved = [
            x
            for x in amounts
            if tag == "all"
            or max(x["base_exit"] or "9999", x["changed_exit"] or "9999") >= "2022"
        ]
        full = profit(target) - profit(base)
        path = profit(diag) - profit(base) - amount
        sizing = profit(target) - profit(diag)
        equal(amount + path + sizing, full)
        yield dict(
            exit=rule,
            scheme=main,
            period=tag,
            stop_only=name,
            base=BASE,
            later_first=sum(x["layer"] == "1" for x in moved),
            earlier_add=sum(x["layer"] == "2" for x in moved),
            better=sum(float(x[field]) > 1e-6 for x in moved),
            fixed_first=locked_first,
            fixed_add=amount - locked_first,
            fixed_total=amount,
            subsequent=path,
            stop_account_delta=profit(diag) - profit(base),
            resize_account_delta=sizing,
            net_delta=full,
            stop_sharpe=diag["sharpe"] - base["sharpe"],
            resize_sharpe=target["sharpe"] - diag["sharpe"],
            delta_sharpe=target["sharpe"] - base["sharpe"],
            stop_dd=diag["drawdown"] - base["drawdown"],
            resize_dd=target["drawdown"] - diag["drawdown"],
            delta_dd=target["drawdown"] - base["drawdown"],
        )


def direct(rule, tag, orders):
    """Evaluate one order at its original E, price and cash without propagating changes."""
    for layer, k in ((1, 3), (2, 1)):
        trade = [
            x
            for x in orders
            if int(x["layer"]) == layer
            and x["requested"]
            and (tag == "all" or x["date"] >= "2022")
        ]
        obs = []
        for x in trade:

            def quantity(distance, x=x, layer=layer):
                n = float(x["N"])
                risk = float(x["risk"])
                caps = [
                    int(x["cash_cap"]),
                    int(x["funding_cap"]),
                    float(x["E"]) * risk / (distance * n),
                ]
                if layer == 1:
                    caps.append(float(x["origin"]) * risk / (distance * n))
                return int(min(caps) / 100) * 100

            old = int(x["shares"])
            assert quantity(2) == old
            new = quantity(k)
            assert old >= new if layer == 1 else old <= new
            # A priced order without a fill has an open quote but no execution price.
            px = float(x["open_price"]) * 1.0005
            if old:
                equal(px, x["price"])
            else:
                assert not x["price"] and x["status"] in ("no_cash", "below_lot")
            obs.append((old, new, px))
        yield dict(
            exit=rule,
            period=tag,
            layer=layer,
            k=k,
            priced=len(obs),
            fills=sum(q > 0 for q, _, _ in obs),
            changed=sum(q != v for q, v, _ in obs),
            before=fsum(q * p for q, _, p in obs),
            after=fsum(v * p for _, v, p in obs),
        )


def stability(rule, tag, stats, series, dates):
    matrix = np.column_stack([series[g] for g in SCHEMES])
    scores = sample_scores(matrix, 60, dict(draws=5000, seed=20261220))
    years = np.array([d[:4] for d in dates[-len(matrix) :]])
    unique = sorted(set(years))
    assert len(unique) == (10 if tag == "all" else 5)
    omitted = np.vstack([sr(matrix[years != y]) for y in unique])
    yearly = np.vstack([np.prod(1 + matrix[years == y], axis=0) - 1 for y in unique])
    contrasts = []
    annual = []
    for i, g in enumerate(SCHEMES):
        a = stats[g]
        a.update(
            years=len(unique),
            profitable_years=int((yearly[:, i] > 0).sum()),
            omit_low=omitted[:, i].min(),
            omit_high=omitted[:, i].max(),
            omit_top=int((np.argmax(omitted, axis=1) == i).sum()),
        )
        for j, y in enumerate(unique):
            annual.append(
                dict(
                    exit=rule,
                    scheme=g,
                    period=tag,
                    year=y,
                    year_return=yearly[j, i],
                    omit_sharpe=omitted[j, i],
                    omit_rank=int((omitted[j, :] > omitted[j, i]).sum()) + 1,
                )
            )
        for control in (BASE, "LB"):
            if control == g:
                continue
            b = stats[control]
            j = SCHEMES.index(control)
            lo, hi = np.quantile(scores[:, i] - scores[:, j], [0.025, 0.975])
            contrasts.append(
                dict(
                    exit=rule,
                    scheme=g,
                    period=tag,
                    base=control,
                    annual=a["annual"] - b["annual"],
                    sharpe=a["sharpe"] - b["sharpe"],
                    drawdown=a["drawdown"] - b["drawdown"],
                    low=lo,
                    high=hi,
                    years_ahead=int((yearly[:, i] > yearly[:, j]).sum()),
                )
            )
    return annual, contrasts


def main(run):
    old = verify(run)
    snap(
        run,
        "validation/round14.py",
        "validation/stability_round4.py",
        "strategies/round3.py",
        "strategies/round4.py",
    )
    summary, diag, adds, tail, attr, mechanical, annual, contrasts = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )
    prior = {(x["key"], x["period"]): x for x in rows(old / "summary.csv")}
    for rule in EXITS:
        stats = {tag: {} for tag in ("all", "post")}
        returns = {tag: {} for tag in stats}
        paired = read_gz(run, rule + "_" + BASE, "fixed")
        for g in (*SCHEMES, *DIAGNOSTICS):
            key = rule + "_" + g
            days, orders, lots, positions, actions = (
                read_gz(run, key, t)
                for t in ("daily", "orders", "lots", "positions", "actions")
            )
            if g in SCHEMES:
                for r in orders:
                    if r["layer"] == "2" and int(r["shares"]):
                        adds.append(
                            dict(
                                scheme=g,
                                date=r["date"],
                                symbol=r["symbol"],
                                layer=2,
                                shares=r["shares"],
                                exit=rule,
                                key=key,
                            )
                        )
            for tag in stats:
                row, obs, series = report(
                    key, tag, days, orders, lots, positions, actions
                )
                if g == "LB":
                    original = prior[key, tag]
                    for k in (
                        "opening",
                        "closing",
                        "sharpe",
                        "annual",
                        "drawdown",
                        "commission",
                        "slippage",
                        "adds",
                        "buys",
                        "worst5_avg",
                        "first_net",
                        "add_net",
                    ):
                        equal(row[k], original[k], 1e-7)
                if g == BASE:
                    mechanical.extend(direct(rule, tag, orders))
                stats[tag][g] = row
                if g in SCHEMES:
                    returns[tag][g] = series
                    summary.append(row)
                    tail.extend(obs)
                else:
                    diag.append(row)
        for tag in stats:
            attr.extend(attribution(rule, tag, paired, stats[tag]))
            yr, compare = stability(
                rule, tag, stats[tag], returns[tag], [x["date"] for x in days]
            )
            annual.extend(yr)
            contrasts.extend(compare)
    qualified = sorted(
        (x for x in summary if x["period"] == "all" and x["drawdown"] >= -0.30),
        key=lambda r: -r["sharpe"],
    )

    def rank(r, ordered):
        return next((j for j, x in enumerate(ordered, 1) if r["key"] == x["key"]), None)

    for r in summary:
        r.update(
            eligible=bool(rank(r, qualified)),
            rank_all=rank(r, qualified),
            rank_exit=rank(r, [x for x in qualified if x["exit"] == r["exit"]]),
        )

    def arrange(r):
        return {
            **{
                k: r[k]
                for k in (
                    "scheme",
                    "period",
                    "opening",
                    "closing",
                    "annual",
                    "sharpe",
                    "drawdown",
                    "exit",
                    "key",
                )
            },
            **r,
        }

    adds.sort(key=lambda x: (x["exit"], x["scheme"], x["date"], x["symbol"]))
    for name, records in (
        ("summary", list(map(arrange, summary))),
        ("add_fills", adds),
        ("diagnostics", list(map(arrange, diag))),
        ("attribution", attr),
        ("sizing", mechanical),
        ("annual", annual),
        ("contrasts", contrasts),
        ("tails", tail),
    ):
        save(run / (name + ".csv"), records)
        print(name, len(records))
    for r in qualified:
        print(
            r["rank_all"],
            r["key"],
            f"{r['annual']:.2%} {r['sharpe']:.4f} {r['drawdown']:.2%}",
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
