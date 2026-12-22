"""From repo root, PYTHONPATH=. .venv/bin/python path/to/replay_control.py."""

import json
from pathlib import Path

from vnpy_research.analytics import summarize
from vnpy_research.breadth import plans, verify
from vnpy_research.config import parse_config
from vnpy_research.data import prepare
from vnpy_research.random_control import lockstep, read
from vnpy_research.reporting import write_csv

from settings import ROOT as OUT, BASE as ROOT, DATA


def inputs():
    config_path = Path("examples/turtle_selectors.json")
    raw = json.loads(config_path.read_text())
    raw["markets"] = {"CN": raw["markets"]["CN"]}
    config = parse_config(raw, base=config_path.parent)
    verify(config, DATA, ROOT)
    market = config.markets[0]
    hist = prepare(config, market, DATA, False)
    assert not hist.blocked
    return config, market, hist


def replay_control():
    config, market, hist = inputs()
    print("PIT and benchmark verified, CN loaded", flush=True)
    ref = read(ROOT / "CN_10_trials.csv")
    curves = read(ROOT / "CN_10_equity.csv")
    schedule = plans(ROOT, market, hist, 10, 100)
    models = lockstep(market, config.experiments[0].strategy, hist, schedule)
    result_dir = OUT / "replay"
    result_dir.mkdir(exist_ok=False)
    for i, result in enumerate(models, 1):
        stat = summarize(result)
        for k, v in stat.items():
            assert str(v) == ref[i - 1][k] or float(v) == float(ref[i - 1][k]), (i, k)
        assert all(
            x["time"].date().isoformat() == r["day"] and x["equity"] == float(r[str(i)])
            for x, r in zip(result.account.curve, curves, strict=True)
        )
        write_csv(result_dir / f"{i}.csv", result.account.trades)
    assert i == 100
    print("100 CN paths confirmed, each daily equity and summary matches", flush=True)


if __name__ == "__main__":
    replay_control()
