"""Independent vn.py runs, with 50/50 as two fee-paying accounts."""

import gc
from collections import defaultdict
from copy import copy
from itertools import product
import json
import numpy as np
from vnpy.alpha import AlphaLab
from ..strategies.positive import tomorrow
from ..strategies.atr_revert import DESIGNS, RevertEngine
from ..validation.atr_book import audit, check, FEES
from .phase_replay import PERIODS
from .report import write, metrics, METHODS
from .positive_run import compressed

WINDOWS = ("all", "pre", "post")
BUDGETS = {"through": ("through",), "touch": ("touch",), "half": ("half_x", "half_t")}


def stats(group):
    daily = [e.ledger for e, valid in group]
    nav = [1000000] + [
        sum(row["nav"] for row in rows) for rows in zip(*daily, strict=True)
    ]
    m = metrics(nav)
    trades = [r for e, v in group for r in e.rounds]
    pnl = [r["surplus"] for r in trades]
    wins = [x for x in pnl if x > 0]
    losses = [x for x in pnl if x < 0]
    fills = [f for e, v in group for f in e.fills]
    fees = sum(sum(f[k] for k in FEES) for f in fills if f["leg"] in ("add", "old"))
    return dict(
        **m,
        within_30pct=m["drawdown"] >= -0.3,
        shares=int(sum(d[-1]["shares"] for d in daily)),
        equiv=int(sum(v["equiv"] for e, v in group)),
        cash=round(sum(d[-1]["cash"] for d in daily), 2),
        open_qty=sum(d[-1]["open_qty"] for d in daily),
        cycles=len(pnl),
        wins=len(wins),
        win_rate=len(wins) / len(pnl) if pnl else None,
        payoff=-np.mean(wins) / np.mean(losses) if losses and wins else None,
        stops=sum(r["reason"] == "stop" for r in trades),
        targets=sum(r["reason"] == "target" for r in trades),
        timeout=sum(r["reason"] == "timeout" for r in trades),
        ambiguous=sum(e.ambiguous for e, v in group),
        net=round(sum(pnl), 2),
        fees_t=round(fees, 2),
        fees=round(sum(sum(f[k] for k in FEES) for f in fills), 2),
        unfilled=sum(len(e.tickets) - len(e.fills) for e, v in group),
        partial=sum(
            0 < o.traded < o.volume for e, v in group for o in e.get_all_orders()
        ),
        guard_rejected=sum(
            t["status"] == "above_bid" for e, v in group for t in e.tickets.values()
        ),
        no_funds=sum(e.no_funds for e, v in group),
    )


def paired(summary):
    ix = {(r["window"], r["scenario"], r["method"], r["design"]): r for r in summary}
    check(
        len(ix)
        == len(summary)
        == len(WINDOWS) * len(BUDGETS) * len(METHODS) * len(DESIGNS),
        "jobs",
    )
    pairs = []
    for w, s in product(WINDOWS, BUDGETS):
        for h in METHODS:
            valid = []
            for k in DESIGNS:
                r = ix[w, s, h, k]
                for base in ("idle", "drip"):
                    b = ix[w, s, h, base]
                    r["vs_" + base] = round(r["end"] - b["end"], 2)
                    r["eq_" + base] = r["equiv"] - b["equiv"]
                r["rank"] = None
                if k not in ("idle", "drip") and r["within_30pct"]:
                    valid.append(r)
            for i, r in enumerate(sorted(valid, key=lambda t: -t["sharpe"]), 1):
                r["rank"] = i
        for k in DESIGNS:
            a, b = (ix[w, s, h, k] for h in METHODS[1:])
            pairs.append(
                dict(
                    window=w,
                    scenario=s,
                    design=k,
                    both_pass=a["within_30pct"] and b["within_30pct"],
                    lower_sharpe=min(a["sharpe"], b["sharpe"]),
                    deeper_drawdown=min(a["drawdown"], b["drawdown"]),
                    delta=b["total"] - a["total"],
                    auction=a["total"],
                    guard02=b["total"],
                    auction_net=a["vs_idle"],
                    guard02_net=b["vs_idle"],
                    rank_auction=a["rank"],
                    rank_guard02=b["rank"],
                )
            )
    return pairs


def replay(a, rules, bars, sub, days, quotes):
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    stats_rows, checks, closed = [], [], []
    with (a.root / "plans.json").open("x") as f:
        json.dump(
            dict(designs=DESIGNS, windows=WINDOWS, budgets=BUDGETS, methods=METHODS), f
        )
    for w in WINDOWS:
        c = copy(a)
        _, c.start, c.end = PERIODS[w]
        sessions = {d: t for d, t in days.items() if c.start <= d <= c.end}
        path = [b for b in bars if str(b.datetime.date()) in sessions]
        opening = [b for i, b in enumerate(path) if i % 8 in (0, 7)]
        for k, s in product(DESIGNS, BUDGETS):
            group = defaultdict(list)
            for label in BUDGETS[s]:
                c.capital = 1000000 // len(BUDGETS[s])
                mode = "rollsix" if label in ("half_t", "touch") else "through"
                signals = None
                for method in METHODS:
                    direct = method == "intraday"
                    e = RevertEngine(
                        lab,
                        c,
                        rules,
                        path if direct else opening,
                        sessions,
                        mode if direct else method,
                        sub if direct else None,
                        signals,
                        mode,
                        design=k,
                        quotes=quotes,
                    )
                    e.run_backtesting()
                    valid = audit(e)
                    meta = dict(
                        window=w, design=k, scenario=s, method=method, book=label
                    )
                    checks.append(meta | valid)
                    out = a.root / w / k / label / method
                    out.mkdir(parents=True)
                    if direct:
                        signals = tomorrow(e.ledger, e.fills)
                        write(
                            out.parent / "signals.csv",
                            [
                                dict(day=d, marks="|".join(m))
                                for d, m in signals.items()
                            ],
                        )
                    for name, rows in (
                        ("daily", e.ledger),
                        ("fills", e.fills),
                        ("orders", e.tickets.values()),
                    ):
                        compressed(out / (name + ".csv.gz"), rows)
                    for r in e.rounds:
                        closed.append(meta | r)
                    group[method].append((e, valid))
            for method in METHODS:
                m = stats(group[method])
                stats_rows.append(
                    dict(window=w, design=k, scenario=s, method=method, **m)
                )
            main = stats_rows[-3]
            print(w, k, s, main["cycles"], main["net"], main["equiv"], flush=True)
            del e, group
            gc.collect()
    pairs = paired(stats_rows)
    check(len(checks) == 324, "account count")
    for key, rows in (
        ("accounts", stats_rows),
        ("checks", checks),
        ("cycles", closed),
        ("pairs", pairs),
    ):
        write(a.root / (key + ".csv"), rows)
