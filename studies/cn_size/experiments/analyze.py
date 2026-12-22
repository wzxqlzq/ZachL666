"""Evaluate realized paths, the common opportunity set and pre-specified rolling windows."""

import json
from collections import defaultdict

import numpy as np
from common import BP, account, args, close, dump, history, save, setup
from exposure import Paths, cross_section, labels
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
    roll,
    tagged,
    tot,
)

from studies.cn_size.validation.ledger import tape


def bucket(x):
    return "a" if x < 1.5 else "b" if x < 2 else "c" if x < 3 else "d"


def run():
    a = args()
    assert all(
        u["same"]
        for u in json.loads((a.run / "baseline_audit.json").read_text()).values()
    )
    a.names = a.data.parent / "pit_sources_20261216/hs300"
    names = labels(a)
    cfg, m, ts, plan = setup(a)
    h = history(a, cfg, m, plan)
    paths = Paths(h, plan)
    rows = defaultdict(list)
    technical = list(paths.technical.values())
    rows["technical"] = technical
    weeks = cross_section(a, h, m, plan)
    print("weekly", len(weeks), "technical", len(technical), flush=True)
    spans = {"full": "2017-01-03", "2022+": "2022-01-01"}
    for p, cut in spans.items():
        ww = [t for t in weeks if t["week"] >= cut]
        tt = [t for t in technical if t["signal"] >= cut]
        rows["weekly_summary"].append(
            dict(
                period=p,
                weeks=len(ww),
                atr_all=med(ww, "atr_all"),
                atr_pick=med(ww, "atr_pick"),
                atr_lower=100 * avg(ww, "atr_lower"),
                vol_all=med(ww, "vol_all"),
                vol_pick=med(ww, "vol_pick"),
                vol_lower=100 * avg(ww, "vol_lower"),
                signals=len(tt),
                technical_median_atr=med(tt, "atr_pct"),
                observations=tot(ww, "selected"),
                universe=tot(ww, "universe"),
            )
        )
    baseline = {}
    checks = []
    for bp in BP:
        daily, orders, trades = tape(a, bp, h, m, plan, names)
        paths.audit(orders, trades)
        cash = paths.episodes(orders, bp, True)
        journeys = paths.episodes(orders, bp, False)
        rows["daily"] += daily
        rows["orders"] += orders
        rows["trades"] += trades
        rows["cash_episodes"] += cash
        rows["episodes"] += journeys
        assert sum(e["rejects"] for e in cash) == sum(
            r["state"] == "insufficient_cash" for r in orders
        )
        rawstats = json.loads((account(a, bp) / "summary.json").read_text())
        levels = np.array([m.initial_cash] + [d["equity"] for d in daily])
        for y in range(2017, 2027):
            j = [i for i, t in enumerate(daily) if t["day"].startswith(str(y))]
            rows["annual"].append(dict(bp=bp, year=y, **perf(levels[j[0] : j[-1] + 2])))
        for p, cut in spans.items():
            d = [t for t in daily if t["day"] >= cut]
            series = levels[-len(d) - 1 :]
            oor = [r for r in orders if r["signal"] >= cut]
            cs = [t for t in cash if t["entry"] >= cut]
            js = [t for t in journeys if t["entry"] >= cut]
            met = dict(
                bp=bp, period=p, **perf(series), **position(d), **execution(oor, cs, js)
            )
            met.update(bridge(trades, cut, met))
            if p == "full":
                for k, k2 in [
                    ("annual", "annualized_pct"),
                    ("cumulative", "return_pct"),
                    ("dd", "max_drawdown_pct"),
                    ("sharpe", "sharpe"),
                    ("usage", "average_usage_pct"),
                    ("win", "win_rate_pct"),
                    ("end", "final_equity"),
                ]:
                    close(met[k], rawstats[k2])
            rows["metrics"].append(met)
            rows["rolling_summary"] += roll(
                bp, p, series, [u["day"] for u in d], rows["rolling"]
            )
            closed = [t for t in trades if t["entry"] >= cut and t["exit"]]
            remain = [t for t in trades if t["entry"] >= cut and not t["exit"]]
            for threshold in [30, 50, 100]:
                row = tagged(bp, p, closed, met["start"], threshold)
                current = [t for t in remain if t["peak_pct"] >= threshold - 1e-9]
                row.update(
                    open_hits=len(current),
                    open_pnl=tot(current),
                    open_invested=tot(current, "invested"),
                )
                rows["winners"].append(row)
            if bp == 100:
                baseline[p] = (closed, met)
            rows["matched"].append(paired(baseline[p][0], closed, baseline[p][1], met))
            tech = [r for r in technical if r["signal"] >= cut]
            for b in ("all", "a", "b", "c", "d"):

                def keep(r):
                    return b == "all" or bucket(r["atr_pct"]) == b

                fixed = [r for r in tech if keep(r)]
                live = [
                    r
                    for r in oor
                    if keep(r)
                    and r["state"] in ("full", "cash_limited", "insufficient_cash")
                ]
                hit = [r for r in live if r["filled"]]
                deals = [t for t in closed if keep(t)]
                targets = [bp / (2 * t["atr_pct"]) for t in fixed]
                rows["atr_groups"].append(
                    dict(
                        period=p,
                        bp=bp,
                        band=b,
                        technical=len(fixed),
                        med_atr=med(fixed, "atr_pct"),
                        med_target=np.median(targets) if targets else None,
                        over25=pc(sum(t >= 25 for t in targets), len(targets)),
                        over50=pc(sum(t >= 50 for t in targets), len(targets)),
                        live=len(live),
                        fills=len(hit),
                        reject=pc(len(live) - len(hit), len(live)),
                        partial=sum(t["state"] == "cash_limited" for t in hit),
                        planned_mean=avg(hit, "target_pct"),
                        actual_mean=avg(hit, "weight_pct"),
                        actual_med=med(hit, "weight_pct"),
                        risk_med=med(hit, "actual_risk"),
                        under_pct=pc(sum(t["fill_ratio"] < 10 for t in hit), len(hit)),
                        closed=len(deals),
                        wins=pc(sum(t["pnl"] > 0 for t in deals), len(deals)),
                        invested=tot(deals, "invested"),
                        pnl=tot(deals),
                        contrib=pc(tot(deals), met["start"]),
                    )
                )
            for s, gg in group(closed, "symbol").items():
                rows["stocks"].append(
                    dict(
                        bp=bp,
                        period=p,
                        symbol=s,
                        name=gg[0]["name"],
                        trades=len(gg),
                        invested=tot(gg, "invested"),
                        pnl=tot(gg),
                        contrib=pc(tot(gg), met["start"]),
                        best_peak=max(t["peak_pct"] for t in gg),
                    )
                )
            print(
                p,
                bp,
                *[
                    round(met[k], 4)
                    for k in (
                        "annual",
                        "sharpe",
                        "dd",
                        "usage",
                        "rejected",
                        "cash_episodes",
                        "missed",
                        "partial",
                    )
                ],
                flush=True,
            )
        checks.append(
            dict(
                bp=bp,
                dates=len(daily),
                orders=len(orders),
                buys=len(trades),
                episodes=len(cash),
                universe_symbols=len(h.daily),
                pnl_reconciled=True,
                shares_cash_marks_verified=True,
                signals_and_exits_verified=True,
            )
        )
    for k, v in rows.items():
        save(a.run / f"{k}.csv", v)
    dump(a.run / "reconciliation.json", checks)


if __name__ == "__main__":
    run()
