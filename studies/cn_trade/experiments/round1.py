"""Run nine separate CSI 300 accounts. Requires a fresh cn_trade run directory."""

import argparse
from datetime import date
import json
from pathlib import Path
import shutil
import sys

from studies.manage import digest, verify
from studies.cn_trade.strategies.round1 import CASES, Rules
from vnpy_research.analytics import summarize
from vnpy_research.breadth import frozen_calendar, project
from vnpy_research.config import parse_config
from vnpy_research.data import prepare
from vnpy_research.engine import replay
from vnpy_research.random_control import read
from vnpy_research.reporting import export_market, write_csv, write_json

ROOT = Path("results/cn_trade")
REF = ROOT / "reference/cap80_v1"
DATA = Path("research_data/pit_cn_us_20261216")
CONFIG = {
    "name": "cap80_round1",
    "start": "2017-01-03",
    "end": "2026-12-16",
    "interval": "1d",
    "markets": {
        "CN": {
            "currency": "CNY",
            "initial_cash": 10_000_000,
            "universe_csv": str(DATA / "CN_membership.csv"),
            "terminal_policy": "zero",
        }
    },
    "strategy": {
        "name": "turtle",
        "entry_window": 55,
        "exit_window": 20,
        "atr_window": 20,
        "risk_per_trade": 0.01,
        "stop_atr_multiple": 2,
    },
    "execution": {
        "commission_bps": 5,
        "slippage_bps": 5,
        "fill_model": "next_bar_open",
    },
}


def candidates(market, history):
    cal = frozen_calendar(market, history)
    weeks = [(d, prev, pool) for d, prev, pool, refresh in cal if refresh]
    picks = read(REF / "selections.csv")
    assert len(picks) == len(weeks) == 510
    lists = {}
    for row, (day, prev, pool) in zip(picks, weeks, strict=True):
        assert prev < day and (row["effective"], row["as_of"]) == (str(day), str(prev))
        stocks = tuple(row["symbols"].split(","))
        assert len(set(stocks)) == len(stocks) == int(row["count"]) == 10
        assert set(stocks) <= set(pool)
        lists[day] = stocks
    schedule = project(cal, lists, 10)
    assert len(schedule) == 510
    assert all(schedule[d].symbols == stocks for d, stocks in lists.items())
    return schedule


def baseline(folder):
    matched = {}
    for name in (
        "signals.csv",
        "orders.csv",
        "equity_curve.csv",
        "trades.csv",
        "entitlements.csv",
    ):
        assert read(folder / name) == read(REF / name), name
        matched[name] = len(read(folder / name))
    assert json.loads((folder / "summary.json").read_bytes()) == json.loads(
        (REF / "summary.json").read_bytes()
    )
    return matched


def main(out: Path):
    if not __debug__:
        raise RuntimeError("Validation requires Python assertions")
    assert (
        out.resolve().parent == ROOT.resolve()
        and out.name.isdigit()
        and not out.is_symlink()
    )
    run = json.loads((out / "run.json").read_bytes())
    assert run["study"] == "cn_trade" and run["run"] == out.name
    assert verify("cn_trade") == run["references"]
    assert (
        digest(REF / "selections.csv")
        == "cb05a389ac16cb59ff70f408676c8f5d30e9249b026e5a642255f777f5cb7ac6"
    )
    accounts = out / "accounts"
    accounts.mkdir()
    write_json(
        out / "design.json",
        dict(
            config=CONFIG,
            cases=CASES,
            control="T0",
            primary="T2",
            selection="cap80_v1",
            entry_history="exclude current day",
            post_opening_nav="2021-12-31",
            selection_sha256=digest(REF / "selections.csv"),
            data_sha256=digest(DATA / "manifest.json"),
            bootstrap=dict(seed=20261219, resamples=5000, blocks=[20, 60, 120]),
            python=sys.version,
            command="python -m studies.cn_trade.experiments.round1 <run>",
        ),
    )
    for module in ("strategies/round1.py", "experiments/round1.py"):
        target = out / "source" / module
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path("studies/cn_trade") / module, target)
    cfg = parse_config(CONFIG)
    (market,) = cfg.markets
    history = prepare(cfg, market, DATA, False)
    assert history.pit and not history.blocked and len(history.sessions) == 2417
    assert len([d for d in history.sessions if d >= date(2022, 1, 1)]) == 1200
    schedule = candidates(market, history)
    print(
        f"Validated {len(schedule)} weeks, {len(history.sessions)} sessions.",
        flush=True,
    )
    write_csv(out / "data_quality.csv", history.quality)
    # The schedule is already frozen and validated against the full universe.
    # Keep the entire history (including post-removal bars) of every possible holding.
    used = {s for selection in schedule.values() for s in selection.symbols}
    history.daily = {s: history.daily[s] for s in used}
    history.actions = {
        d: [a for a in events if a.symbol in used]
        for d, events in history.actions.items()
    }
    print(f"Replaying all dates for {len(used)} distinct candidates.", flush=True)
    rows = []
    for key, (buy, sell) in CASES.items():
        model = Rules(cfg.strategy, buy, sell)
        result = replay(market, model.cfg, history, model, schedule)
        stats = summarize(result)
        export_market(accounts / key, result, stats)
        if key == "T0":
            check = baseline(accounts / key)
            write_json(out / "baseline.json", check)
            print("Original Turtle replay matched:", check, flush=True)
        rows.append(dict(case=key, buy=buy, sell=sell, **stats))
        print(
            key,
            buy,
            sell,
            stats["annualized_pct"],
            stats["sharpe"],
            stats["max_drawdown_pct"],
            flush=True,
        )
        del result
    write_csv(out / "full.csv", rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    main(parser.parse_args().run)
