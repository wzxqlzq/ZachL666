"""Run fixed scenarios, including two lagged auction controls."""

import csv
from collections import Counter
import numpy as np
from vnpy.alpha import AlphaLab
from ..strategies.engine import StockEngine
from ..validation.audit import audit, FEES


def write(path, rows):
    rows = list(rows)
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        if rows:
            w = csv.DictWriter(f, fieldnames=rows[0].keys())
            w.writeheader()
            w.writerows(rows)


def next_open(ledger):
    # One common instruction tape. Same-day round trips net out at the close.
    previous = set()
    signals = {}
    for today, tomorrow in zip(ledger, ledger[1:], strict=False):
        held = set(filter(None, today["legs"].split("|")))
        signals[tomorrow["day"]] = (sorted(held - previous), sorted(previous - held))
        previous = held
    return signals


def metrics(nav):
    a = np.array(nav, dtype=float)
    r = a[1:] / a[:-1] - 1
    dd = a / np.maximum.accumulate(a) - 1
    s = r.std(ddof=1) if len(r) > 1 else 0
    return dict(
        total=a[-1] / a[0] - 1,
        drawdown=dd.min(),
        sharpe=r.mean() * np.sqrt(252) / s if s else 0,
        end=a[-1],
        days=len(r),
    )


def summary(e, closed):
    status = Counter(t["status"] for t in e.tickets.values())
    m = metrics([e.capital] + [r["nav"] for r in e.ledger])
    return dict(
        case=e.case,
        **m,
        buys=len(e.fills) - len(closed),
        sells=len(closed),
        win_rate=sum(r["net"] > 0 for r in closed) / len(closed) if closed else None,
        fees=round(sum(sum(f[k] for k in FEES) for f in e.fills), 4),
        dividend=round(sum(r["dividend"] for r in e.ledger), 2),
        final_shares=e.ledger[-1]["shares"],
        unfilled=len(e.tickets) - status["filled"],
        partial=sum(0 < o.traded < o.volume for o in e.get_all_orders()),
        cash_reduced=sum(
            0 < t["shares"] < t["target"] and t["status"] == "filled"
            for t in e.tickets.values()
        ),
        guard_rejected=status["above_bid"],
        lone_low=sum(
            b["before"].startswith("l_buy") and "|" not in b["before"]
            for b in e.strategy.boxes
        ),
        duplicate_low=sum(
            f["leg"] == "l_buy#2" and f["side"] == "BUY" for f in e.fills
        ),
        **{k: round(sum(f[k] for f in e.fills), 4) for k in FEES},
        within_30pct=m["drawdown"] >= -0.30,
    )


SCENARIOS = ("rollsix", "fine", "through", "commission_only", "no_slip", "by_id")
METHODS = ("intraday", "auction", "guard02")


def replay(args, rules, bars, sub, sessions):
    lab = AlphaLab(str(args.root / "lab"))
    # Alpha computes gross PnL. The broker charges the historically applicable fees.
    lab.add_contract_setting(args.symbol, 0, 0, 1, 0.01)
    output, checks, yearly = [], [], []
    scenarios = (
        SCENARIOS if args.zero_slip_commission is None else ("rollsix", "through")
    )
    for scenario in scenarios:
        signals = None
        for method in METHODS:
            case = scenario if method == "intraday" else method
            label = scenario if method == "intraday" else scenario + "__" + method
            folder = args.root / label
            folder.mkdir()
            e = StockEngine(
                lab,
                args,
                rules,
                bars,
                sessions,
                case,
                sub if case == "fine" else None,
                signals,
                scenario,
            )
            e.run_backtesting()
            closed, check = audit(e)
            key = dict(case=label, scenario=scenario, method=method)
            checks.append(check | key)
            for name, rows in [
                ("daily", e.ledger),
                ("fills", e.fills),
                ("orders", e.tickets.values()),
                ("closed", closed),
            ]:
                write(folder / (name + ".csv"), rows)
            if method == "intraday":
                write(folder / "boxes.csv", e.strategy.boxes)
                signals = next_open(e.ledger)
                write(
                    folder / "next_open.csv",
                    [
                        dict(day=d, entries="|".join(b), exits="|".join(s))
                        for d, (b, s) in signals.items()
                    ],
                )
            stats = summary(e, closed) | key
            output.append(stats)
            print(label, stats["total"], stats["drawdown"], stats["sells"], flush=True)
            start = e.capital
            for year in sorted({r["day"][:4] for r in e.ledger}):
                group = [r["nav"] for r in e.ledger if r["day"].startswith(year)]
                yearly.append(dict(**key, year=year, **metrics([start] + group)))
                start = group[-1]
    actual = {(r["scenario"], r["method"]) for r in output}
    if len(actual) != len(output) or actual != {
        (s, m) for s in scenarios for m in METHODS
    }:
        raise ValueError("Missing or duplicated scenario")
    pairs = []
    for scenario in scenarios:
        pair = [
            r for r in output if r["scenario"] == scenario and r["method"] != "intraday"
        ]
        pairs.append(
            dict(
                scenario=scenario,
                both_pass=all(r["within_30pct"] for r in pair),
                lower_sharpe=min(r["sharpe"] for r in pair),
                deeper_drawdown=min(r["drawdown"] for r in pair),
                return_delta=pair[1]["total"] - pair[0]["total"],
            )
        )
    write(args.root / "paired.csv", pairs)
    write(args.root / "summary.csv", output)
    write(args.root / "annual.csv", yearly)
    write(args.root / "checks.csv", checks)
