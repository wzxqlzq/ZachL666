"""Freeze the prior comparisons and run the same seven accounts in five environments."""

import numpy as np
from dataclasses import replace
from pathlib import Path
import sys

from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round1 import CONFIG, baseline
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round5 import (
    NAMES,
    CONTROLS,
    SCENARIOS,
    Exit,
    build_panel,
    save_panel,
    DECAY,
    FACTOR,
)
from vnpy_research.analytics import summarize
from vnpy_research.config import parse_config
from vnpy_research.engine import replay_steps
from vnpy_research.reporting import write_csv, write_json, export_market


def prior(run):
    history = run / "prior"
    history.mkdir()
    hashes = {}
    for v in ("002", "004", "005", "006"):
        src = run.parent / v / "metrics/daily.csv"
        path = history / (v + ".csv")
        with path.open("xb") as f:
            f.write(src.read_bytes())
        hashes[v] = digest(path)
        assert hashes[v] == digest(src)
    return dict(previous_daily=hashes)


def main(run):
    h, schedule = load(run)
    assert digest(run / "inputs.json") == digest(run.parent / "006/inputs.json")
    snap(
        run,
        "strategies/round2.py",
        "strategies/round3.py",
        "experiments/round2.py",
        "strategies/round4.py",
        "strategies/round5.py",
        "experiments/round5_plan.md",
        "experiments/round5.py",
    )
    plan = run / "source/experiments/round5_plan.md"
    design = dict(
        config=CONFIG,
        primary=["V3", "V1"],
        decay=DECAY,
        factor=FACTOR,
        rules=NAMES,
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
    panel = build_panel(run, h, schedule)
    save_panel(run, panel)
    write_json(
        run / "features.json",
        dict(
            sha256=digest(run / "volatility.npz"),
            min_median=panel.medians.min(axis=0).tolist(),
            nonpositive=int((panel.medians <= 0).sum()),
        ),
    )
    actions = group_actions(h)
    models = {}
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
                "name": "cap80_round5",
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
        for k in NAMES:
            models[tag, k] = Exit(cfg.strategy, k, actions, bps, panel)
            engines[tag, k] = replay_steps(
                market,
                cfg.strategy,
                h,
                models[tag, k],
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
    width_stats = []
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
        if tag == "base" and k != "V0":
            obs = models[tag, k].observations
            for period, start in (("all", "2017"), ("post", "2022")):
                sub = np.array([r[2:] for r in obs if str(r[0]) >= start])
                w = sub[:, 0]
                q = np.quantile(w, [0.1, 0.5, 0.9])
                width_stats.append(
                    dict(
                        case=k,
                        period=period,
                        n=len(w),
                        p10=q[0],
                        median=q[1],
                        p90=q[2],
                        ratchet_median=np.median(sub[:, 1]),
                        tightened=float(np.mean(sub[:, 1] + 1e-10 < w)),
                        binding=float(np.mean(sub[:, 2])),
                        zero=int((w == 0).sum()),
                        over=int((w >= 1).sum()),
                    )
                )
        if tag == "base" and k in CONTROLS:
            if k == "V0":
                write_json(run / "baseline.json", baseline(out))
            matches[k] = {p.name: digest(p) for p in out.iterdir()}
            assert len(matches[k]) == 6 and all(
                digest(run.parent / "006/accounts/base" / CONTROLS[k] / f) == x
                for f, x in matches[k].items()
            )
        summary.append(dict(scenario=tag, case=k, **sm))
        print(tag, k, sm["closed"], flush=True)
    write_json(run / "controls.json", matches)
    assert len(summary) == 35
    write_csv(run / "widths.csv", width_stats)
    write_csv(run / "full.csv", summary)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
