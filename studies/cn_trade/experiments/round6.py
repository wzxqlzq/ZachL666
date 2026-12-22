"""Run the five registered exits. No scenario changes or parameter searches."""

from pathlib import Path
import sys
import json
import numpy as np

from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round1 import CONFIG
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round6 import NAMES, Panel, Exit, ratio
from studies.manage import digest
from vnpy_research.analytics import summarize
from vnpy_research.config import parse_config
from vnpy_research.engine import replay_steps
from vnpy_research.reporting import export_market, write_json, write_csv


def main(run):
    design = json.loads((run / "design.json").read_bytes())
    assert design["cases"] == NAMES and design["config"] == CONFIG
    assert digest(run / "source/experiments/round6_plan.md") == design["plan"]
    assert (run / "events.csv").is_file() and (run / "stages.csv").is_file()
    assert digest(run / "source/strategies/round6.py") == digest(
        Path("studies/cn_trade/strategies/round6.py")
    )
    snap(run, "experiments/round6.py")
    h, schedule = load(run)
    panel = Panel.read(run)
    cfg = parse_config(CONFIG)
    (market,) = cfg.markets
    actions = group_actions(h)
    past = h.completed(55)
    bars = {}
    models = {
        k: Exit(cfg.strategy, k, actions, market.execution.slippage_bps, panel)
        for k in NAMES
    }
    engines = {
        k: replay_steps(market, cfg.strategy, h, model, schedule, past, bars)
        for k, model in models.items()
    }
    out = run / "accounts"
    out.mkdir()
    for i, d in enumerate(sorted(h.sessions), 1):
        h.rebase(past, d)
        today = {s: v[d] for s, v in h.daily.items() if d in v}
        bars.clear()
        bars.update((s, b) for s, b in today.items() if b.volume > 0)
        for engine in engines.values():
            assert next(engine) == d
        for s, b in today.items():
            past[s].append(b)
            del past[s][:-55]
        if i % 500 == 0:
            print(d, len(engines), "accounts", flush=True)
    full = []
    widths = []
    for k, engine in engines.items():
        try:
            next(engine)
        except StopIteration as done:
            result = done.value
        else:
            raise RuntimeError("Incomplete replay")
        sm = summarize(result)
        export_market(out / k, result, sm)
        if k == "B":
            hashes = {p.name: digest(p) for p in (out / k).iterdir()}
            assert len(hashes) == 6 and all(
                digest(run.parent / "006/accounts/base/F10" / n) == v
                for n, v in hashes.items()
            )
            write_json(run / "baseline.json", hashes)
        full.append(dict(case=k, **sm))
        print(k, sm["closed"], "closed", flush=True)
        for tag, start in (("all", 2017), ("post", 2022)):
            sub = [x for x in models[k].observations if x[0].year >= start]
            obs = np.array([x[2:] for x in sub])
            nominal = obs[:, 0]
            q = np.quantile(nominal, [0.10, 0.50, 0.90])
            missing = (
                sum(
                    ratio(panel.at(d, s), 0 if k[0] == "S" else 2) is None
                    for d, s, *_ in sub
                )
                if k != "B"
                else 0
            )
            widths.append(
                dict(
                    period=tag,
                    case=k,
                    n=len(sub),
                    missing=missing,
                    over=sum(nominal >= 1),
                    p10=q[0],
                    p50=q[1],
                    p90=q[2],
                    actual=np.median(obs[:, 1]),
                    binding=obs[:, 2].mean(),
                    limited=np.mean(obs[:, 1] + 1e-10 < nominal),
                )
            )
    write_csv(run / "full.csv", full)
    write_csv(run / "widths.csv", widths)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
