"""Screen only on the two old windows. Freeze a single comparison before validation."""

from copy import copy
import gc
import csv
from dataclasses import asdict
import json
from pathlib import Path
import sys
from itertools import product
import numpy as np
from vnpy.alpha import AlphaLab
from studies.manage import digest
from .adaptive_replay import root_hash
from .report import metrics, summary, next_open, write, METHODS
from .run import prepare, get_args
from .data import load, read_bars
from ..strategies.decade import DecadeEngine, BASE, PASSIVE, DESIGNS
from ..validation.audit import audit, check

PANELS = {
    "early": ("2020-01-01", "2020-03-01", "2022-12-31"),
    "recent": ("2022-10-01", "2023-01-01", "2025-12-31"),
    "old": ("2017-01-01", "2017-01-03", "2019-12-31"),
    "new": ("2025-10-01", "2026-01-01", "2026-12-16"),
    "all": ("2017-01-01", "2017-01-03", "2026-12-16"),
}
PRIOR = {"early": "031", "recent": "030"}
DATA_HASH = "b834a25798c5efd689c514c67a92ec7741377c25256cd6399b240239aaa3addf"


def frozen_prior(base, window):
    n = PRIOR[window]
    pins = json.loads((Path(__file__).parents[1] / "adaptive_pins.json").read_bytes())
    src = base / n / "SHA256SUMS"
    check(digest(src) == pins[n], "Prior manifest")
    return {
        path: h for h, path in (r.split("  ", 1) for r in src.read_text().splitlines())
    }


def select(records):
    ranked = []
    for k in DESIGNS:
        group = [r for r in records if r["design"] == k and r["method"] == "intraday"]
        check(len(group) == 4, "incomplete training")
        low_ret, low_sharpe, worst_dd, min_sells = (
            min(r[field] for r in group)
            for field in ("total", "sharpe", "drawdown", "sells")
        )
        eligible = (
            k not in PASSIVE and low_ret > 0 and worst_dd >= -0.15 and min_sells >= 10
        )
        ranked.append(
            dict(
                design=k,
                eligible=eligible,
                low_sharpe=low_sharpe,
                worst_dd=worst_dd,
                low_ret=low_ret,
                min_sells=min_sells,
            )
        )
    ranked.sort(
        key=lambda r: (not r["eligible"], -r["low_sharpe"], -r["low_ret"], r["design"])
    )
    chosen = next(r for r in ranked if r["design"] not in PASSIVE | {BASE})
    return chosen, ranked


def seeds(a):
    with (a.bars.parent / "warm.csv").open() as f:
        history = {r["day"]: float(r["close"]) for r in csv.DictReader(f)}
    bars = read_bars(a.bars, a.symbol, 30, list(history))
    check(len(history) == 60 and max(history) < "2017", "warmup")
    return [
        (bar, history[str(bar.datetime.date())] if i % 8 == 7 else None)
        for i, bar in enumerate(bars)
    ]


def segments(ledger, capital):
    years = sorted({d["day"][:4] for d in ledger})
    ranges = [(y, y, y) for y in years]
    if len(years) == 10:
        ranges.extend(
            [
                ("prior", "2017", "2019"),
                ("middle", "2020", "2025"),
                ("tail", "2026", "2026"),
            ]
        )
    for name, lo, hi in ranges:
        base = next((r["nav"] for r in reversed(ledger) if r["day"][:4] < lo), capital)
        group = [r for r in ledger if lo <= r["day"][:4] <= hi]
        yield dict(
            period=name, start_nav=base, **metrics([base] + [r["nav"] for r in group])
        )


def paired(records):
    for i in range(0, len(records), 3):
        _, x, y = records[i : i + 3]
        check(x["method"] == "auction" and y["method"] == "guard02", "unpaired")
        yield {k: x[k] for k in ("window", "design", "scenario", "rep")} | dict(
            both_pass=x["within_30pct"] and y["within_30pct"],
            lower_sharpe=min(x["sharpe"], y["sharpe"]),
            deeper_drawdown=min(x["drawdown"], y["drawdown"]),
            return_delta=y["total"] - x["total"],
        )


def rank(records):
    groups = {}
    for r in records:
        r["rank"] = ""
        if r["within_30pct"] and r["design"] not in PASSIVE:
            groups.setdefault(
                (r["window"], r["scenario"], r["method"], r["rep"]), []
            ).append(r)
    for group in groups.values():
        for n, r in enumerate(sorted(group, key=lambda r: -r["sharpe"]), 1):
            r["rank"] = n


def jobs(task, pick):
    if task == "screen":
        for w, k, s in product(PRIOR, DESIGNS, ("through", "fine")):
            yield w, k, s, 0
    elif task == "validate":
        for w, k, s in product(
            ("all", "old", "new"),
            (BASE, pick, "hold", "passive20"),
            ("through", "fine", "touch", "half_t", "half_x"),
        ):
            yield w, k, s, 0
        for k in (BASE, pick):
            yield "old", k, "daily_close", 0
    elif task == "mix":
        for i in range(1, 101):
            yield "all", pick, "mix", i
    else:
        raise ValueError(task)


def run(a, task, lock, side):
    rules, dbhash = prepare(a)
    check(
        (a.symbol, a.market, a.capital, a.atr_n, a.daily_atr, a.zero_slip_commission)
        == ("601288.SSE", "CN", 1000000, 14, False, 0.000084),
        "parameters",
    )
    check(a.bars.parent.name == "abc_decade_v1", "pinned bars")
    screening = task == "screen"
    pick = None
    if not screening:
        record = json.loads(lock.read_bytes())
        selected = a.root.parent / record["screen"]
        check(
            digest(selected / "SHA256SUMS") == record["manifest"]
            and digest(selected / "selection.json") == record["selection"],
            "locked decision",
        )
        for name in (
            "strategies/decade.py",
            "strategies/engine.py",
            "strategies/adaptive.py",
            "experiments/decade_replay.py",
        ):
            check(
                digest(selected / "source" / name) == digest(a.root / "source" / name),
                name,
            )
        pick = (
            BASE
            if side == "base"
            else json.loads((selected / "selection.json").read_bytes())["design"]
        )
    bars, sub, sessions = load(a, rules, dbhash, archive_close=True)
    if not screening:
        check(digest(a.root / "quality.csv") == DATA_HASH, "source mismatch")
    preload = [] if screening else seeds(a)
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    past = {w: frozen_prior(a.root.parent, w) for w in PRIOR}
    records, checks, annual, splits = [], [], [], []
    panels = {}
    work = list(jobs(task, pick))
    with (a.root / "plan.json").open("x") as f:
        json.dump(
            dict(
                task=task,
                side=side,
                pick=pick,
                jobs=work,
                windows=PANELS,
                settings={k: asdict(v) for k, v in DESIGNS.items()},
            ),
            f,
            indent=2,
            ensure_ascii=False,
        )
    for w in dict.fromkeys(j[0] for j in work):
        warm, start, end = PANELS[w]
        subset = {d: s for d, s in sessions.items() if warm <= d <= end}
        path = [b for b in bars if warm <= str(b.datetime.date()) <= end]
        opening = [b for i, b in enumerate(path) if i % 8 in (0, 7)]
        prior = preload if w in ("old", "all") else []
        for period, k, s, rep in work:
            if period != w:
                continue
            args = copy(a)
            args.start = start
            args.capital = cap = 500000 if s.startswith("half") else 1000000
            mode = (
                "mix" if rep else "rollsix" if s in ("touch", "half_t") else "through"
            )
            m = 5 if s == "fine" else 30
            seed = 970000 + rep if rep else None
            folder = a.root / w / k / (s if not rep else f"mix{rep}")
            detail = rep <= 1
            signals = None
            price_path = path
            if s == "daily_close":
                price_path = [copy(b) for b in path]
                for bar in price_path[7::8]:
                    c = subset[str(bar.datetime.date())].close
                    bar.close_price = c
                    bar.high_price = max(bar.high_price, c)
                    bar.low_price = min(bar.low_price, c)
            for h in METHODS:
                meta = dict(
                    window=w,
                    design=k,
                    scenario=s,
                    method=h,
                    rep=rep,
                    capital=cap,
                    seed=seed,
                )
                direct = h == "intraday"
                replay = price_path if direct or screening else opening
                e = DecadeEngine(
                    lab,
                    args,
                    rules,
                    replay,
                    subset,
                    mode if direct else h,
                    sub if direct and m == 5 else None,
                    signals,
                    mode,
                    design=k,
                    seed=seed,
                    prior=prior,
                )
                e.run_backtesting()
                closed, audit_row = audit(e)
                if direct:
                    signals = next_open(e.ledger)
                if detail:
                    out = folder / h
                    out.mkdir(parents=True)
                    for name, rows in (
                        ("fills", e.fills),
                        ("daily", e.ledger),
                        ("orders", e.tickets.values()),
                        ("closed", closed),
                    ):
                        write(out / (name + ".csv"), rows)
                    if direct:
                        write(
                            folder / "signals.csv",
                            [
                                dict(day=d, buy="|".join(b), sell="|".join(x))
                                for d, (b, x) in signals.items()
                            ],
                        )
                regression = screening and k == BASE
                if regression:
                    for name in ("fills.csv", "daily.csv"):
                        check(
                            digest(out / name)
                            == past[w][f"{BASE}_{m}_through_1000000_0/{h}/{name}"],
                            f"prior {w} {m} {h} {name}",
                        )
                checks.append(meta | audit_row | dict(regression=regression))
                stats = summary(e, closed)
                check(stats["slippage"] == 0, "slippage")
                pnl = sum(row["net"] for row in closed)
                stats.update(
                    closed_net=pnl,
                    open_net=stats["end"] - cap - pnl,
                    exposure=np.mean(
                        [r["shares"] * r["close"] / r["nav"] for r in e.ledger]
                    ),
                    strict_count=sum(
                        t.get("required_fen", 0) for t in e.tickets.values()
                    ),
                    submitted=len(e.tickets),
                )
                if detail:
                    annual.extend(meta | year for year in segments(e.ledger, cap))
                if cap == 500000:
                    nav = np.array([cap] + [r["nav"] for r in e.ledger])
                    if s == "half_t":
                        panels[w, k, h] = nav
                    else:
                        splits.append(
                            dict(
                                window=w,
                                design=k,
                                method=h,
                                **metrics(panels.pop((w, k, h)) + nav),
                            )
                        )
                records.append(meta | stats)
                del e
            if not rep or rep % 10 == 0:
                print(
                    w,
                    k,
                    s,
                    rep,
                    *(round(x["total"], 6) for x in records[-3:]),
                    flush=True,
                )
            if len(records) % 30 == 0:
                gc.collect()
    check(len(records) == 3 * len(work) and not panels, "incomplete")
    rank(records)
    if screening:
        chosen, ranked = select(records)
        with (a.root / "selection.json").open("x") as f:
            json.dump(chosen, f, indent=2)
        write(a.root / "ranking.csv", ranked)
        print("selection", chosen)
    for name, rows in (
        ("summary", records),
        ("annual", annual),
        ("checks", checks),
        ("splits", splits),
        ("paired", list(paired(records))),
    ):
        if rows:
            write(a.root / (name + ".csv"), rows)
    root_hash(a.root)


if __name__ == "__main__":
    task, lock, side = sys.argv[1:4]
    del sys.argv[1:4]
    run(get_args(), task, Path(lock), side)
