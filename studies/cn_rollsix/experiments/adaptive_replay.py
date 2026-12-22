"""Replay the fixed adaptive panel, or seeds for an explicitly named shortlist."""

from copy import copy
from dataclasses import asdict
import json
from pathlib import Path
from itertools import product
import sys
import gc
import numpy as np
from vnpy.alpha import AlphaLab
from studies.manage import digest
from .report import METHODS, summary, metrics, write, next_open
from .ladder_replay import WINDOWS
from .run import get_args, prepare
from .data import load
from ..validation.audit import check, audit
from ..strategies.adaptive import (
    DENSE,
    PRIMARY,
    EXTRA,
    AdaptiveEngine,
    RULES,
    PREVIOUS,
    PASSIVE,
)
from .ladder_report import PINS

CASES = [
    ("through", 30, 1000000),
    ("through", 5, 1000000),
    ("rollsix", 30, 1000000),
    ("through", 30, 500000),
    ("rollsix", 30, 500000),
]


def root_hash(folder):
    with (folder / "SHA256SUMS").open("x") as f:
        for p in sorted(folder.rglob("*")):
            rel = p.relative_to(folder)
            if p.is_file() and rel.parts[0] not in {
                "lab",
                "tmp",
                "main.log",
                "SHA256SUMS",
            }:
                f.write(f"{digest(p)}  {rel}\n")


def main(a, baseline, task, count, keys):
    rules, dbhash = prepare(a)
    window, quality = WINDOWS[a.start, a.end]
    check(digest(baseline / "SHA256SUMS") == PINS[window], "Prior panel changed")
    pinned = {
        n: h
        for h, n in (
            x.split("  ", 1) for x in (baseline / "SHA256SUMS").read_text().splitlines()
        )
    }
    check(
        (
            a.market,
            a.symbol,
            a.atr_n,
            a.daily_atr,
            a.capital,
            a.atr_parameter,
            a.atr_offset,
            a.step,
            a.zero_slip_commission,
        )
        == ("CN", "601288.SSE", 14, False, 1000000, 1, 0, 0.5, 0.000084),
        "Bad parameters",
    )
    bars, sub, sessions = load(a, rules, dbhash)
    check(digest(a.root / "quality.csv") == quality, "Input version changed")
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    if task in ("panel", "extra", "dense"):
        check(not keys and count == 0, "unexpected selection")
        keys = list({"panel": PRIMARY, "extra": EXTRA, "dense": DENSE}[task])
        scenarios = [(*c, 0) for c in CASES]
    else:
        check(
            task == "mix"
            and 0 < count <= 1000
            and keys
            and len(set(keys)) == len(keys),
            "invalid mix",
        )
        scenarios = [("mix", 30, 1000000, i) for i in range(1, count + 1)]
    with (a.root / "plans.json").open("x") as f:
        json.dump({k: asdict(RULES[k]) for k in keys}, f, ensure_ascii=False, indent=2)
    records, checks, yearly, splits = [], [], [], []
    panels = {}
    # Auction accounts only use the open and the final daily mark.
    opening_bars = [b for i, b in enumerate(bars) if i % 8 in (0, 7)]
    for (mode, m, cap, rep), k in product(scenarios, keys):
        args = copy(a)
        args.capital = cap
        seed = ((410000 if window == "early" else 810000) + rep) if rep else None
        folder = a.root / f"{k}_{m}_{mode}_{cap}_{rep}"
        detail = rep <= 1
        signals = None
        for method in METHODS:
            case = mode if method == "intraday" else method
            key = dict(
                window=window,
                plan=k,
                minutes=m,
                mode=mode,
                capital=cap,
                rep=rep,
                seed=seed,
                method=method,
            )
            e = AdaptiveEngine(
                lab,
                args,
                rules,
                opening_bars if rep and method != "intraday" else bars,
                sessions,
                case,
                sub if m == 5 and method == "intraday" else None,
                signals,
                mode,
                key=k,
                seed=seed,
            )
            e.run_backtesting()
            closed, valid = audit(e)
            if rep == 1 and method != "intraday":
                control = AdaptiveEngine(
                    lab,
                    args,
                    rules,
                    bars,
                    sessions,
                    case,
                    None,
                    signals,
                    mode,
                    key=k,
                    seed=seed,
                )
                control.run_backtesting()
                check(
                    control.ledger == e.ledger
                    and [
                        {x: y for x, y in row.items() if x != "tick"}
                        for row in control.fills
                    ]
                    == [
                        {x: y for x, y in row.items() if x != "tick"} for row in e.fills
                    ],
                    "Opening-only mismatch",
                )
                del control
            if method == "intraday":
                signals = next_open(e.ledger)
            if detail:
                output = folder / method
                output.mkdir(parents=True)
                for fn, rows in [
                    ("daily", e.ledger),
                    ("orders", e.tickets.values()),
                    ("fills", e.fills),
                    ("closed", closed),
                ]:
                    write(output / (fn + ".csv"), rows)
                if method == "intraday":
                    write(
                        folder / "signals.csv",
                        [
                            dict(day=d, buy="|".join(b), sell="|".join(s))
                            for d, (b, s) in signals.items()
                        ],
                    )
            recon = cap == 1000000 and not rep and k in PREVIOUS
            if recon:
                prefix = f"{PREVIOUS[k]}_{m}_{mode}/{method}/"
                for name in ("fills.csv", "daily.csv"):
                    check(
                        digest(output / name) == pinned[prefix + name],
                        f"Regression {prefix}{name}",
                    )
            checks.append(key | valid | dict(prior_check=recon))
            stats = summary(e, closed)
            pnl = sum(x["net"] for x in closed)
            gates = [
                t["required_fen"] for t in e.tickets.values() if "required_fen" in t
            ]
            stats.update(
                exposure=np.mean(
                    [r["shares"] * r["close"] / r["nav"] for r in e.ledger]
                ),
                closed_net=pnl,
                open_net=stats["end"] - cap - pnl,
                core_sells=sum(t["leg"] == "core" for t in closed),
                gated_orders=len(gates),
                strict_orders=sum(gates),
                strict_fills=sum(
                    e.tickets[f["order"]].get("required_fen", 0) for f in e.fills
                ),
            )
            check(stats["slippage"] == 0, "Unexpected cost")
            if detail:
                start = cap
                for y in sorted({r["day"][:4] for r in e.ledger}):
                    portion = [r["nav"] for r in e.ledger if r["day"].startswith(y)]
                    yearly.append(key | dict(year=y, **metrics([start] + portion)))
                    start = portion[-1]
            if cap == 500000:
                nav = np.array([cap] + [x["nav"] for x in e.ledger])
                if mode == "through":
                    panels[k, method] = nav
                else:
                    splits.append(
                        dict(
                            window=window,
                            plan=k,
                            method=method,
                            **metrics(panels.pop((k, method)) + nav),
                        )
                    )
            records.append(key | stats)
            del e
        if not rep or rep % 10 == 0:
            print(
                k,
                mode,
                m,
                cap,
                rep,
                *(round(x["total"], 6) for x in records[-3:]),
                flush=True,
            )
        if len(records) % 30 == 0:
            gc.collect()
    check(
        not panels and len(records) == len(scenarios) * len(keys) * 3, "Missing results"
    )
    pairs = []
    for mode, m, cap, rep in scenarios:
        selected = {
            (r["plan"], r["method"]): r
            for r in records
            if (r["mode"], r["minutes"], r["capital"], r["rep"]) == (mode, m, cap, rep)
        }
        for method in METHODS:
            group = sorted(
                [
                    selected[k, method]
                    for k in keys
                    if k not in PASSIVE and selected[k, method]["within_30pct"]
                ],
                key=lambda r: -r["sharpe"],
            )
            for i, r in enumerate(group, 1):
                r["rank"] = i
        for k in keys:
            x, y = [selected[k, h] for h in METHODS[1:]]
            pairs.append(
                dict(
                    window=window,
                    plan=k,
                    mode=mode,
                    minutes=m,
                    capital=cap,
                    rep=rep,
                    both_pass=x["within_30pct"] and y["within_30pct"],
                    lower_sharpe=min(x["sharpe"], y["sharpe"]),
                    deeper_drawdown=min(x["drawdown"], y["drawdown"]),
                    return_delta=y["total"] - x["total"],
                )
            )
    for r in records:
        r.setdefault("rank", "")
    for file, rows in [
        ("summary", records),
        ("checks", checks),
        ("annual", yearly),
        ("paired", pairs),
        ("splits", splits),
    ]:
        if rows:
            write(a.root / (file + ".csv"), rows)
    root_hash(a.root)


if __name__ == "__main__":
    base, task, count, keys = sys.argv[1:5]
    del sys.argv[1:5]
    main(get_args(), Path(base), task, int(count), keys.split(",") if keys else [])
