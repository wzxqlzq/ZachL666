"""Freeze the prior comparisons and run the same nine accounts in five environments."""

from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
import sys

from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round1 import CONFIG, baseline
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round4 import CASES, FROZEN, SCENARIOS, Exit
from studies.cn_trade.validation.round1 import rows
from vnpy_research.analytics import summarize
from vnpy_research.config import parse_config
from vnpy_research.engine import replay_steps
from vnpy_research.reporting import write_csv, write_json, export_market


def prior(run):
    history = run / "prior"
    history.mkdir()
    leaders = {}
    for k in FROZEN:
        amounts = Counter()
        for r in rows(run.parent / "005/accounts" / k / "trades.csv"):
            amounts[r["symbol"]] += float(r["net_pnl"])
        leaders[k] = amounts.most_common(1)[0]
    assert sorted({x[0] for x in leaders.values()}) == list(SCENARIOS["dropBoth"][1])
    hashes = {}
    for v in ("002", "004", "005"):
        src = run.parent / v / "metrics/daily.csv"
        path = history / (v + ".csv")
        with path.open("xb") as f:
            f.write(src.read_bytes())
        hashes[v] = digest(path)
        assert hashes[v] == digest(src)
    return dict(top=leaders, previous_daily=hashes)


def main(run):
    h, schedule = load(run)
    assert digest(run / "inputs.json") == digest(run.parent / "005/inputs.json")
    snap(
        run,
        "strategies/round2.py",
        "strategies/round3.py",
        "strategies/round4.py",
        "experiments/round2.py",
        "experiments/round4_plan.md",
        "experiments/round4.py",
    )
    plan = run / "source/experiments/round4_plan.md"
    design = dict(
        config=CONFIG,
        primary=["G3C", "F10"],
        rules={k: asdict(s) for k, s in CASES.items()},
        scenarios=SCENARIOS,
        seed=20261219,
        draws=5000,
        blocks=[60, 20, 120],
        python=sys.version,
        plan=digest(plan),
        **prior(run),
    )
    write_json(run / "design.json", design)
    print("Frozen", design["plan"], flush=True)
    actions = group_actions(h)
    past = h.completed(55)
    bars = {}
    engines = {}
    folder = run / "accounts"
    folder.mkdir()
    for tag, (bps, omit) in SCENARIOS.items():
        (folder / tag).mkdir()
        cfg = parse_config(
            {
                **CONFIG,
                "name": "cap80_round4",
                "execution": {
                    **CONFIG["execution"],
                    "commission_bps": bps,
                    "slippage_bps": bps,
                },
            }
        )
        (market,) = cfg.markets
        pools = {
            d: replace(s, symbols=tuple(x for x in s.symbols if x not in omit))
            for d, s in schedule.items()
        }
        for k in CASES:
            engines[tag, k] = replay_steps(
                market,
                cfg.strategy,
                h,
                Exit(cfg.strategy, k, actions, bps),
                pools,
                past,
                bars,
            )
    for i, day in enumerate(sorted(h.sessions), 1):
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
        if i % 250 == 0:
            print(day, len(engines), "accounts", flush=True)
    summary = []
    matches = {}
    for (tag, k), engine in engines.items():
        try:
            next(engine)
        except StopIteration as done:
            result = done.value
        else:
            raise RuntimeError("Incomplete replay")
        sm = summarize(result)
        out = folder / tag / k
        export_market(out, result, sm)
        if tag == "base" and k in FROZEN:
            if k == "S0":
                write_json(run / "baseline.json", baseline(out))
            matches[k] = {p.name: digest(p) for p in out.iterdir()}
            assert len(matches[k]) == 6 and all(
                digest(run.parent / "005/accounts" / k / f) == x
                for f, x in matches[k].items()
            )
        summary.append(dict(scenario=tag, case=k, **sm))
        print(tag, k, sm["closed"], flush=True)
    write_json(run / "controls.json", matches)
    assert len(summary) == 45
    write_csv(run / "full.csv", summary)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
