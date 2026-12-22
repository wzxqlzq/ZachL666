"""Frozen cap80 schedule. The only shared mutable input is the market data window."""

from dataclasses import asdict
from pathlib import Path
import sys

from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round1 import CONFIG, baseline
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round3 import CASES, PRIMARY, Exit
from vnpy_research.analytics import summarize
from vnpy_research.config import parse_config
from vnpy_research.engine import replay_steps
from vnpy_research.reporting import write_csv, write_json, export_market


def main(run):
    h, schedule = load(run)
    config = {**CONFIG, "name": "cap80_round3"}
    cfg = parse_config(config)
    (market,) = cfg.markets
    out = run / "accounts"
    out.mkdir()
    snap(
        run,
        "strategies/round2.py",
        "experiments/round2.py",
        "strategies/round3.py",
        "experiments/round3.py",
    )
    write_json(
        run / "design.json",
        dict(
            config=config,
            selection="cap80_v1",
            primary=PRIMARY,
            cases={k: asdict(r) for k, r in CASES.items()},
            rules=[
                "Every arm keeps 55-bar breakout, ATR20, 1% risk, initial stop 2 ATR. Close signals, next eligible open.",
                "A: only initial stop until highest high since purchase meets adjusted fill times (1+threshold).",
                "H: also allow previous 20-bar low breakdown before switching to trailing only.",
                "Activating high can be on current day. End-of-day trailing signal if close <= high times (1-gap).",
                "Ratchet on tiers and activation, adjust on ex-dates. Fixed stop always has priority.",
            ],
            periods={
                "all": ["2017-01-03", "2026-12-16"],
                "post_opening_nav": "2021-12-31",
            },
            metric="Closed trades grouped by exit. Nonnegative peak minus positive realized net PnL divided by total peaks.",
            matched="S0 256 original entries; common closed set by entry date, plus all entries marked at the end.",
            bootstrap={"seed": 20261219, "draws": 5000, "blocks": [20, 60, 120]},
            python=sys.version,
            command="python -m studies.cn_trade.experiments.round3 <run>",
        ),
    )
    actions = group_actions(h)
    past = h.completed(55)
    bars = {}
    engines = {
        k: replay_steps(
            market,
            cfg.strategy,
            h,
            Exit(cfg.strategy, k, actions, market.execution.slippage_bps),
            schedule,
            past,
            bars,
        )
        for k in CASES
    }
    for day in sorted(h.sessions):
        h.rebase(past, day)
        today = {s: series[day] for s, series in h.daily.items() if day in series}
        bars.clear()
        bars.update((s, b) for s, b in today.items() if b.volume > 0)
        for engine in engines.values():
            tick = next(engine)
            assert tick == day
        for sym, b in today.items():
            past[sym].append(b)
            del past[sym][:-55]
        if day.month == 12 and day.day >= 25 and day.weekday() == 4:
            print(day, "processed", len(engines), "accounts", flush=True)
    table = []
    for k, engine in engines.items():
        try:
            next(engine)
        except StopIteration as done:
            result = done.value
        else:
            raise RuntimeError("Incomplete replay")
        sm = summarize(result)
        export_market(out / k, result, sm)
        if k == "S0":
            checks = baseline(out / k)
            write_json(run / "baseline.json", checks)
            print("Turtle matched", checks, flush=True)
        table.append(dict(case=k, name=CASES[k].name, **sm))
        print(
            k,
            *(
                round(sm[f], 6)
                for f in ("annualized_pct", "sharpe", "max_drawdown_pct", "closed")
            ),
            flush=True,
        )
    assert len(table) == 41
    write_csv(run / "full.csv", table)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
