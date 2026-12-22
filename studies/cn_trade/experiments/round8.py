"""Run only the close-confirmation comparison registered in round8_plan.md."""

import json
import sys
from pathlib import Path
from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import load, snap, check
from studies.cn_trade.experiments.round1 import CONFIG
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round8 import CASES, Exit
from vnpy_research.analytics import summarize
from vnpy_research.config import parse_config
from vnpy_research.engine import replay_steps
from vnpy_research.reporting import export_market, write_json

PLAN = "87a948b68979d498592991b67a6ac544416234eb5980b0fb8139d7f327bd8427"
FORWARD = "b3ee399134e2527fa168822ff798dea6f68027d6bc3c1787d568c6dc322dd0a7"


def verify(run):
    check(run)
    assert digest(run.parent / "006/forward.json") == FORWARD
    assert digest(run / "source/experiments/round8_plan.md") == PLAN
    assert (
        digest(run / "inputs.json")
        == digest(run.parent / "012/inputs.json")
        == digest(run.parent / "006/inputs.json")
    )
    assert digest(run / "inputs.json") == digest(run.parent / "005/inputs.json")
    assert digest(Path("studies/cn_trade/strategies/round3.py")) == digest(
        run.parent / "005/source/strategies/round3.py"
    )
    for id in ("006", "012"):
        assert (
            json.loads((run.parent / id / "design.json").read_bytes())["config"]
            == CONFIG
        )


def main(run):
    check(run)
    if not (run / "source/experiments/round8_plan.md").exists():
        snap(run, "experiments/round8_plan.md")
    verify(run)
    snap(
        run,
        "experiments/round8.py",
        "strategies/round8.py",
        "strategies/round2.py",
        "strategies/round3.py",
        "experiments/round2.py",
    )
    write_json(
        run / "design.json",
        dict(
            config=CONFIG,
            cases=CASES,
            main_pair=["C10", "H10"],
            seed=20261219,
            draws=5000,
            block=60,
            plan=PLAN,
            forward=FORWARD,
            python=sys.version,
            selection="cap80_v1",
            inputs=digest(run / "inputs.json"),
        ),
    )
    h, schedule = load(run)
    cfg = parse_config(CONFIG)
    (market,) = cfg.markets
    events = group_actions(h)
    past = h.completed(55)
    bars = {}
    engines = {
        k: replay_steps(
            market,
            cfg.strategy,
            h,
            Exit(cfg.strategy, k, events, market.execution.slippage_bps),
            schedule,
            past,
            bars,
        )
        for k in CASES
    }
    folder = run / "accounts"
    folder.mkdir()
    for day in sorted(h.sessions):
        h.rebase(past, day)
        today = {s: a[day] for s, a in h.daily.items() if day in a}
        bars.clear()
        bars.update((s, b) for s, b in today.items() if b.volume > 0)
        for engine in engines.values():
            assert next(engine) == day
        for s, b in today.items():
            past[s].append(b)
            del past[s][:-55]
    for k, engine in engines.items():
        try:
            next(engine)
        except StopIteration as done:
            result = done.value
        else:
            raise RuntimeError("incomplete replay")
        export_market(folder / k, result, summarize(result))
        assert len(result.account.curve) == 2417
        if k != "C10":
            refs = [run.parent / "005/accounts" / k]
            if k in ("S0", "F10"):
                refs.append(run.parent / "012/accounts" / k)
            files = {p.name: digest(p) for p in (folder / k).iterdir()}
            assert len(files) == 6
            for ref in refs:
                assert files == {p.name: digest(p) for p in ref.iterdir()}
                print(k, ref, "all 6 files match byte for byte")
        print(
            k,
            len(result.account.curve),
            "sessions",
            len(result.account.trades),
            "entries",
            flush=True,
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
