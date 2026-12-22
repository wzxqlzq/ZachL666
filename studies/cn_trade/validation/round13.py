"""Risk-qualified ranking, tail outcomes, fixed-entry bridge and stability."""

from math import fsum, ceil
from pathlib import Path
from statistics import mean
import sys
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round13 import SCHEMES, EXITS, verify, read_gz
from studies.cn_trade.validation.audit_round10 import equal
from studies.cn_trade.validation.round1 import save, metrics, START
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
        risk = 2 * float(x["N"]) * int(x["shares"])
        assert notional <= float(x["E"]) * float(x["capital"]) + 1e-6
        assert risk <= float(x["E"]) * float(x["risk"]) + 1e-6
    assert (not adds) == (scheme == "US")
    assert not partial or scheme.startswith("L")
    first_orders = [x for x in fills if x["layer"] == "1"]

    def avg(k):
        return mean(float(r[k]) for r in day)

    data = dict(
        scheme=scheme,
        period=tag,
        exit=rule,
        key=key,
        first_weight=mean(
            float(x["price"]) * int(x["shares"]) / float(x["E"]) for x in first_orders
        ),
        first_risk=mean(
            float(x["N"]) * 2 * int(x["shares"]) / float(x["E"]) for x in first_orders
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
        funding_tighter=sum(float(r["atr_pct"]) < 0.025 for r in fills),
        risk_tighter=sum(float(r["atr_pct"]) > 0.025 for r in fills),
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


def bridge(rule, scheme, tag, fixed, results):
    unified = results[scheme]
    layer = results["L" + scheme[1]]
    subset = [r for r in fixed if r["exit_rule"] == rule]
    post = tag == "post"
    changed = [r for r in subset if r["early"] == "1"]
    counted = [r for r in changed if not post or r["u_exit"] >= "2022"]
    big = [r for r in counted if r["big"] == "1"]
    field = "post_delta" if post else "delta"
    amount = total(changed, field)
    first = total(changed, "post_first" if post else "first_delta")
    top = max(changed, key=lambda r: abs(float(r[field])))
    pnl_gap = (
        layer["closing"] - layer["opening"] - unified["closing"] + unified["opening"]
    )
    equal(amount, total(subset, field), 0.0001)
    return dict(
        exit=rule,
        scheme="L" + scheme[1],
        base=scheme,
        paired=len(subset),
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
        return_delta=layer["total"] - unified["total"],
        fixed_over_u=amount / unified["opening"],
    )


def compare(rule, tag, account_data, returns, dates, stable, annual, contrasts):
    matrix = np.column_stack([returns[k] for k in SCHEMES])
    years = np.array([s[:4] for s in dates[-len(matrix) :]])
    assert len(set(years)) == (10 if tag == "all" else 5)
    scores = sample_scores(matrix, 60, dict(draws=5000, seed=20261220))
    # Within-exit ranks use the original grid, with no extra rolling screen.
    for i, scheme in enumerate(SCHEMES):
        observations = []
        for year in sorted(set(years)):
            mask = years == year
            subset = matrix[mask, i]
            reduced = sr(matrix[~mask])
            obs = dict(
                exit=rule,
                scheme=scheme,
                period=tag,
                year=year,
                sessions=int(mask.sum()),
                calendar_return=np.prod(1 + subset) - 1,
                calendar_sharpe=sr(subset),
                omit_sharpe=reduced[i],
                omit_rank=int((reduced > reduced[i]).sum()) + 1,
            )
            annual.append(obs)
            observations.append(obs)
        one = dict(
            exit=rule,
            scheme=scheme,
            period=tag,
            years=len(observations),
            profitable_years=sum(x["calendar_return"] > 0 for x in observations),
            omit_min=min(x["omit_sharpe"] for x in observations),
            omit_max=max(x["omit_sharpe"] for x in observations),
            omit_best=min(x["omit_rank"] for x in observations),
            omit_worst=max(x["omit_rank"] for x in observations),
            omit_top=sum(x["omit_rank"] == 1 for x in observations),
            bootstrap_top=np.mean(np.argmax(scores, axis=1) == i),
        )
        stable.append(one)
        account_data[scheme].update(one)
        controls = []
        if scheme.startswith("L"):
            controls.append(("exit", "U" + scheme[1]))
        if scheme[1] != "E":
            controls.append(("schedule", scheme[0] + "E"))
        if scheme != "US":
            controls.append(("single", "US"))
        for what, base in controls:
            j = SCHEMES.index(base)
            delta = scores[:, i] - scores[:, j]
            low, high = np.quantile(delta, [0.025, 0.975])
            changes = {
                k: account_data[scheme][k] - account_data[base][k]
                for k in (
                    "annual",
                    "sharpe",
                    "drawdown",
                    "usage",
                    "effective_avg",
                    "worst5_avg",
                    "worst_trade",
                    "top5_net",
                    "commission",
                    "slippage",
                )
            }
            contrasts.append(
                dict(
                    exit=rule,
                    scheme=scheme,
                    base=base,
                    period=tag,
                    comparison=what,
                    **changes,
                    low=low,
                    high=high,
                    positive_share=np.mean(delta > 0),
                    years_ahead=sum(
                        np.prod(1 + matrix[years == y, i])
                        > np.prod(1 + matrix[years == y, j])
                        for y in set(years)
                    ),
                )
            )


def main(run):
    verify(run)
    snap(
        run,
        "validation/round13.py",
        "validation/stability_round4.py",
        "strategies/round3.py",
        "strategies/round4.py",
    )
    summary = []
    adds = []
    annual = []
    stable = []
    contrasts = []
    bridges = []
    tails = []
    fixed_pairs = []
    for rule in EXITS:
        stats = {tag: {} for tag in ("all", "post")}
        series = {tag: {} for tag in stats}
        fixed = {}
        for scheme in SCHEMES:
            key = rule + "_" + scheme
            days, orders, lots, positions, actions = [
                read_gz(run, key, k)
                for k in ("daily", "orders", "lots", "positions", "actions")
            ]
            if scheme.startswith("U") and scheme != "US":
                matched = read_gz(run, key, "fixed")
                fixed[scheme] = matched
                fixed_pairs.extend(matched)
            for r in orders:
                if int(r["layer"]) > 1 and int(r["shares"]) > 0:
                    adds.append(
                        dict(
                            scheme=scheme,
                            date=r["date"],
                            symbol=r["symbol"],
                            layer=r["layer"],
                            shares=r["shares"],
                            exit=rule,
                            key=key,
                        )
                    )
            for tag in stats:
                row, tail, rates = report(
                    key, tag, days, orders, lots, positions, actions
                )
                stats[tag][scheme] = row
                series[tag][scheme] = rates
                tails.extend(tail)
                summary.append(row)
        for tag in stats:
            compare(
                rule,
                tag,
                stats[tag],
                series[tag],
                [x["date"] for x in days],
                stable,
                annual,
                contrasts,
            )
            for scheme, matched in fixed.items():
                bridges.append(bridge(rule, scheme, tag, matched, stats[tag]))
    qualified = sorted(
        [x for x in summary if x["period"] == "all" and x["drawdown"] >= -0.30],
        key=lambda x: -x["sharpe"],
    )

    def rank(r, ranked):
        return next((j for j, x in enumerate(ranked, 1) if x["key"] == r["key"]), None)

    def arrange(r):
        first = [
            "scheme",
            "period",
            "opening",
            "closing",
            "annual",
            "sharpe",
            "drawdown",
            "exit",
            "key",
        ]
        return {**{k: r[k] for k in first}, **r}

    for row in summary:
        row.update(
            eligible=bool(rank(row, qualified)),
            rank_all=rank(row, qualified),
            rank_exit=rank(row, [x for x in qualified if x["exit"] == row["exit"]]),
        )
    summary = [arrange(r) for r in summary]
    adds.sort(key=lambda x: (x["exit"], x["scheme"], x["date"], x["symbol"]))
    for name, records in (
        ("summary", summary),
        ("add_fills", adds),
        ("tails", tails),
        ("attribution", bridges),
        ("fixed", fixed_pairs),
        ("contrasts", contrasts),
        ("stability", stable),
        ("annual", annual),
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
