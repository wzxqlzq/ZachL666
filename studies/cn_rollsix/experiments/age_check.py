"""Post-hoc check on the two age-based policies already present at screening."""

from copy import copy
from itertools import product
from dataclasses import asdict, replace
import sys
import gc
import json
import numpy as np
from vnpy.alpha import AlphaLab
from studies.manage import digest
from .run import get_args, prepare
from .data import load
from .report import METHODS, metrics, next_open, write, summary
from .decade_replay import DATA_HASH, seeds, rank, paired, segments, root_hash
from ..validation.audit import audit, check
from ..strategies.decade import DESIGNS, DecadeEngine


def run(a, task):
    rules, dbhash = prepare(a)
    check(
        (a.symbol, a.market, a.capital, a.zero_slip_commission)
        == ("601288.SSE", "CN", 1000000, 0.000084),
        "settings",
    )
    bars, sub, sessions = load(a, rules, dbhash, archive_close=True)
    check(digest(a.root / "quality.csv") == DATA_HASH, "coverage")
    prior = seeds(a)
    opening = [b for i, b in enumerate(bars) if i % 8 in (0, 7)]
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    if task == "blend":
        DESIGNS["blend"] = replace(
            DESIGNS["release"],
            title="浅档较重＋60 日解限",
            weights=DESIGNS["shallow"].weights,
        )
        keys = ("blend",)
    else:
        check(task == "age", "unknown test")
        keys = ("cost", "release")
    with (a.root / "plan.json").open("x") as f:
        json.dump(
            dict(task=task, settings={k: asdict(DESIGNS[k]) for k in keys}),
            f,
            indent=2,
            ensure_ascii=False,
        )
    stats, checks, annual, splits = [], [], [], []
    half = {}
    for k, s in product(keys, ("through", "fine", "touch", "half_t", "half_x")):
        c = copy(a)
        c.capital = cap = 500000 if s.startswith("half") else 1000000
        mode = "rollsix" if s in ("touch", "half_t") else "through"
        signals = None
        for h in METHODS:
            direct = h == "intraday"
            meta = dict(
                window="all",
                design=k,
                scenario=s,
                method=h,
                rep=0,
                capital=cap,
                seed=None,
            )
            e = DecadeEngine(
                lab,
                c,
                rules,
                bars if direct else opening,
                sessions,
                mode if direct else h,
                sub if direct and s == "fine" else None,
                signals,
                mode,
                design=k,
                prior=prior,
            )
            e.run_backtesting()
            closed, valid = audit(e)
            checks.append(meta | valid)
            out = a.root / "all" / k / s / h
            out.mkdir(parents=True)
            if direct:
                signals = next_open(e.ledger)
                write(
                    out.parent / "signals.csv",
                    [
                        dict(day=d, buy="|".join(b), sell="|".join(x))
                        for d, (b, x) in signals.items()
                    ],
                )
            for name, rows in (
                ("daily", e.ledger),
                ("fills", e.fills),
                ("orders", e.tickets.values()),
                ("closed", closed),
            ):
                write(out / (name + ".csv"), rows)
            row = summary(e, closed)
            pnl = sum(r["net"] for r in closed)
            stats.append(
                meta
                | row
                | dict(
                    closed_net=pnl,
                    open_net=row["end"] - cap - pnl,
                    exposure=np.mean(
                        [r["shares"] * r["close"] / r["nav"] for r in e.ledger]
                    ),
                )
            )
            annual.extend(meta | year for year in segments(e.ledger, cap))
            if cap == 500000:
                nav = np.array([cap] + [r["nav"] for r in e.ledger])
                if s == "half_t":
                    half[h] = nav
                else:
                    splits.append(
                        dict(
                            window="all",
                            design=k,
                            method=h,
                            **metrics(half.pop(h) + nav),
                        )
                    )
            del e
        gc.collect()
        print(k, s, *(round(x["total"], 6) for x in stats[-3:]))
    rank(stats)
    for name, rows in (
        ("summary", stats),
        ("checks", checks),
        ("annual", annual),
        ("splits", splits),
        ("paired", list(paired(stats))),
    ):
        write(a.root / (name + ".csv"), rows)
    root_hash(a.root)


if __name__ == "__main__":
    task = sys.argv.pop(1)
    run(get_args(), task)
