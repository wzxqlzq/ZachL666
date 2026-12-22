"""Nine independent accounts, synchronized on market data only."""

from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
import sys

from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round1 import CONFIG, baseline
from studies.cn_trade.strategies.round2 import LABELS, RULES, ExitRule
from vnpy_research.analytics import summarize
from vnpy_research.config import parse_config
from vnpy_research.engine import replay_steps
from vnpy_research.reporting import write_csv, write_json, export_market


def group_actions(history):
    events = defaultdict(list)
    for d in sorted(history.actions):
        for a in history.actions[d]:
            events[a.symbol].append(a)
    return events


def main(run):
    h, schedule = load(run)
    config = {**CONFIG, "name": "cap80_round2"}
    cfg = parse_config(config)
    (market,) = cfg.markets
    folder = run / "accounts"
    folder.mkdir()
    snap(run, "strategies/round2.py", "experiments/round2.py")
    by_symbol = group_actions(h)
    models = {
        k: ExitRule(cfg.strategy, k, by_symbol, market.execution.slippage_bps)
        for k in LABELS
    }
    write_json(
        run / "design.json",
        dict(
            config=config,
            exits=LABELS,
            rules=RULES,
            settings={k: asdict(m.cfg) for k, m in models.items()},
            full=["2017-01-03", "2026-12-16"],
            post_opening="2021-12-31",
            selection="cap80_v1",
            benchmark="S0",
            python=sys.version,
            giveback="For closed trades by exit date: sum(peak positive net profit - positive realized net profit) / sum(peak positive net profit). Include realized net profit in peak. Exclude exit-day high.",
            matched="All 256 baseline filled purchases. Same date, shares, fees, initial stop. No recycling. Report open positions separately.",
            command="python -m studies.cn_trade.experiments.round2 <run>",
        ),
    )
    assert all(m.cfg.history == 55 for m in models.values())
    past = h.completed(55)
    bars = {}
    engines = {
        k: replay_steps(market, m.cfg, h, m, schedule, past, bars)
        for k, m in models.items()
    }
    for day in sorted(h.sessions):
        h.rebase(past, day)
        today = {s: series[day] for s, series in h.daily.items() if day in series}
        bars.clear()
        bars.update((s, b) for s, b in today.items() if b.volume > 0)
        for gen in engines.values():
            tick = next(gen)
            assert tick == day
        for s, b in today.items():
            past[s].append(b)
            del past[s][:-55]
    table = []
    for k, gen in engines.items():
        try:
            next(gen)
        except StopIteration as done:
            result = done.value
        else:
            raise RuntimeError("Incomplete daily replay")
        summary = summarize(result)
        export_market(folder / k, result, summary)
        if k == "S0":
            checks = baseline(folder / k)
            write_json(run / "baseline.json", checks)
            print("Original Turtle exactly reproduced", checks, flush=True)
        table.append(dict(case=k, name=LABELS[k], **summary))
        print(
            k,
            LABELS[k],
            *(
                round(summary[f], 5)
                for f in ("annualized_pct", "sharpe", "max_drawdown_pct", "closed")
            ),
            flush=True,
        )
    write_csv(run / "full.csv", table)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
