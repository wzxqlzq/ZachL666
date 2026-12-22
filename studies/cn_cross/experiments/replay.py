"""Replay two frozen CSI300 schedules crossed with two exits in independent books."""

from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import shutil
import sys

import duckdb
import numpy as np

from studies.manage import digest, verify
from studies.cn_cross.strategies.exit import TenPercent
from vnpy_research.analytics import summarize
from vnpy_research.breadth import frozen_calendar, project
from vnpy_research.config import parse_config
from vnpy_research.data import History, Request
from vnpy_research.data.actions import load_actions
from vnpy_research.data.pit import Daily, verify as verify_pit
from vnpy_research.engine import replay_steps
from vnpy_research.markets import Slot
from vnpy_research.random_control import read
from vnpy_research.reporting import export_market, write_csv, write_json
from vnpy_research.strategies import Turtle

ROOT = Path("results/cn_cross")
CODE = Path("studies/cn_cross")
REF = ROOT / "reference"
CONTROLS = {"A": "cap_v1", "B": "f10_v1", "C": "r4_v1"}
SCENARIOS = {
    "base": (5, []),
    "double": (10, []),
    "ex938": (5, ["600938.SSE"]),
    "ex988": (5, ["601988.SSE"]),
    "exBoth": (5, ["600938.SSE", "601988.SSE"]),
}
PIT_SHA = "f3fea19942cbfaff7ee15df840b554951e0a86fc3e03ff800aeb6cafb26c9b47"
PICKS = {
    "cap_v1": "cb05a389ac16cb59ff70f408676c8f5d30e9249b026e5a642255f777f5cb7ac6",
    "r4_v1": "e40d1aafd08e0897a999bd85d44c4e85b276da60b2ffc9b0e65906d5a1c9c4c7",
}


class Quotes:
    """Use a contiguous private array instead of keeping every bar in memory."""

    def __init__(self, days, array):
        self.days, self.array = days, array

    def __iter__(self):
        return (d for d in self.days if d in self)

    def __contains__(self, d):
        return d in self.days and self.array[self.days[d], 4] > 0

    def __len__(self):
        return int(np.count_nonzero(self.array[:, 4]))

    def __getitem__(self, d):
        if d not in self:
            raise KeyError(d)
        return tuple(map(float, self.array[self.days[d]]))


def checked_schedule(calendar, rows):
    weekly = [w for w in calendar if w[3]]
    assert len(weekly) == len(rows) == 510
    ranks = {}
    for (d, prior, universe, _), row in zip(weekly, rows, strict=True):
        assert prior < d and (str(d), str(prior)) == (row["effective"], row["as_of"])
        picks = tuple(row["symbols"].split(","))
        assert len(picks) == len(set(picks)) == int(row["count"]) == 10
        assert set(picks) <= set(universe)
        ranks[d] = picks
    schedule = project(calendar, ranks, 10)
    assert all(schedule[d].symbols == v for d, v in ranks.items())
    return schedule


def history(data, out, cfg, *, extra_schedules=None):
    (market,) = cfg.markets
    slots = market.rules.sessions(
        cfg.start - timedelta(days=2 * cfg.warmup + 30), cfg.end
    )
    sessions = {
        d: [Slot(day[0].start, day[-1].end, day[0].start)]
        for d, day in slots.items()
        if d >= cfg.start
    }
    warm = [d for d in slots if d < cfg.start][-cfg.warmup :]
    assert len(warm) == 120 and len(sessions) == 2417
    assert list(map(str, sessions)) == [
        r["day"] for r in read(data / "CN_sessions.csv")
    ]
    idx = {d: j for j, d in enumerate([*warm, *sessions])}
    picks = {key: read(REF / key / "selections.csv") for key in PICKS}
    schedule_hashes = dict(PICKS)
    for key, path in (extra_schedules or {}).items():
        assert key not in picks
        picks[key] = read(path)
        schedule_hashes[key] = digest(path)
    symbols = sorted(
        {s for rows in picks.values() for r in rows for s in r["symbols"].split(",")}
    )
    loc = {s: i for i, s in enumerate(symbols)}
    raw = np.lib.format.open_memmap(
        out / "bars.npy", mode="w+", dtype="float64", shape=(len(loc), len(idx), 5)
    )
    settings = {
        "threads": 1,
        "memory_limit": "80MB",
        "temp_directory": str(out / "tmp"),
    }
    with duckdb.connect(config=settings) as db:
        cur = db.execute(
            """SELECT symbol,d,o,h,l,c,v FROM read_parquet(?)
            WHERE d BETWEEN ? AND ? AND symbol IN (SELECT unnest(?))
            AND quality NOT IN ('suspended','quarantine','no_volume')""",
            [str(data / "CN.parquet"), min(idx), max(idx), symbols],
        )
        while batch := cur.fetchmany(2048):
            for s, d, o, high, low, c, v in batch:
                i, j = loc[s], idx[d]
                assert v > 0 and not raw[i, j, 4]
                raw[i, j] = (round(o, 2), round(high, 2), round(low, 2), round(c, 2), v)
    raw.flush()
    h = History(sessions=sessions, pit=True, daily_only=True, governed=True)
    h.actions = load_actions(data, set(symbols), min(idx), max(idx))
    stamps = {d: datetime.combine(d, time.min, market.rules.tz) for d in idx}
    h.daily = {s: {} for s in market.lots}
    for s, i in loc.items():
        daily = Daily(Request(s, market.rules, "1d", min(idx), max(idx), {}), stamps)
        daily.rows = Quotes(idx, raw[i])
        h.daily[s] = daily
    for row in read(data / "CN_securities.csv"):
        if row["end_exclusive"] and row["end_exclusive"] <= str(max(sessions)):
            s = row["symbol"]
            end = date.fromisoformat(row["end_exclusive"])
            h.terminals.setdefault(max(end, min(sessions)), set()).add(s)
            d = date.fromisoformat(row["settlement"])
            if d in sessions:
                h.settlements.setdefault(d, {})[s] = (
                    float(row["recovery"]) if row["recovery"] else None,
                    row["terminal_type"],
                )
    cal = frozen_calendar(market, h)
    pools = {key: checked_schedule(cal, rows) for key, rows in picks.items()}
    h.daily = {s: h.daily[s] for s in symbols}
    overlap = []
    for d, prior, _, refresh in cal:
        if refresh:
            a, b = [set(pools[k][d].symbols) for k in PICKS]
            overlap.append(
                dict(
                    day=d,
                    prior=prior,
                    common=len(a & b),
                    cap_only=",".join(sorted(a - b)),
                    r4_only=",".join(sorted(b - a)),
                )
            )
    write_csv(out / "weeks.csv", overlap)
    write_json(
        out / "inputs.json",
        dict(
            data=str(data),
            manifest=PIT_SHA,
            schedules=schedule_hashes,
            symbols=symbols,
            days=list(map(str, idx)),
            bar_sha=digest(out / "bars.npy"),
        ),
    )
    return h, pools


def run(data, out, *, budgets=False, cap_test=False):
    if not __debug__:
        raise RuntimeError("Assertions must be enabled.")
    assert (
        out.resolve().parent == ROOT.resolve()
        and out.name.isdecimal()
        and not out.is_symlink()
    )
    runinfo = json.loads((out / "run.json").read_bytes())
    assert runinfo["study"] == "cn_cross" and runinfo["run"] == out.name
    assert runinfo["references"] == verify("cn_cross")
    assert digest(data / "manifest.json") == PIT_SHA
    verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
    for key, expected in PICKS.items():
        assert digest(REF / key / "selections.csv") == expected
    config = json.loads((CODE / "experiments/config.json").read_bytes())
    assert data / "CN_membership.csv" == Path(config["markets"]["CN"]["universe_csv"])
    folder = out / "accounts"
    folder.mkdir()
    risks = (
        {"base": 100, "r075": 75, "r050": 50, "r030": 30, "r025": 25} if budgets else {}
    )
    caps = {}
    if cap_test:
        assert not budgets
        risks = {"base": 100, "cap20": 100, "r050": 50}
        caps = {"cap20": 0.20}
    scenarios = {tag: (5, []) for tag in risks} if risks else SCENARIOS
    for sub in ("experiments", "strategies", "references"):
        shutil.copytree(
            CODE / sub,
            out / "source" / sub,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    write_json(
        out / "design.json",
        dict(
            plan=digest(out / "plan.md"),
            config=config,
            scenarios=scenarios,
            risk_bp=risks,
            size_caps=caps,
            argv=sys.argv,
            python=sys.version,
            duckdb=duckdb.__version__,
            numpy=np.__version__,
            data_verify=(out / "dataset.log").read_text().strip(),
            controls=CONTROLS,
        ),
    )
    h, pools = history(data, out, parse_config(config))
    print("Validated both weekly schedules", len(h.daily), "symbols")
    events = defaultdict(list)
    for day in sorted(h.actions):
        for a in h.actions[day]:
            events[a.symbol].append(a)
    past = h.completed(55)
    bars, engines = {}, {}
    for tag, (cost, omit) in scenarios.items():
        (folder / tag).mkdir()
        execution = dict(config["execution"], commission_bps=cost, slippage_bps=cost)
        strategy_config = dict(
            config["strategy"], risk_per_trade=risks.get(tag, 100) / 10000
        )
        cfg = parse_config(dict(config, execution=execution, strategy=strategy_config))
        (market,) = cfg.markets
        assert cfg.strategy.history == 55
        for key in "ABCD":
            pool = pools["cap_v1" if key in "AB" else "r4_v1"]
            schedule = {
                d: replace(sel, symbols=tuple(s for s in sel.symbols if s not in omit))
                for d, sel in pool.items()
            }
            strategy = (
                Turtle(cfg.strategy)
                if key in "AC"
                else TenPercent(cfg.strategy, events)
            )
            if tag in caps:
                from studies.cn_cross.strategies.capped import Capped

                strategy = Capped(strategy, caps[tag])
            engines[tag, key] = replay_steps(
                market, cfg.strategy, h, strategy, schedule, past, bars
            )
    for day in sorted(h.sessions):
        h.rebase(past, day)
        bars.clear()
        bars.update((s, series[day]) for s, series in h.daily.items() if day in series)
        for engine in engines.values():
            tick = next(engine)
            assert tick == day
        for s, b in bars.items():
            past[s].append(b)
            del past[s][:-55]
    verified = []
    for (tag, key), engine in engines.items():
        try:
            next(engine)
        except StopIteration as end:
            result = end.value
        else:
            raise RuntimeError("Expected completed replay")
        account = folder / tag / key
        summary = summarize(result)
        export_market(account, result, summary)
        if tag == "base" and key in CONTROLS:
            for name in (
                "signals.csv",
                "orders.csv",
                "equity_curve.csv",
                "trades.csv",
                "entitlements.csv",
                "summary.json",
            ):
                src = REF / CONTROLS[key] / name
                assert digest(account / name) == digest(src), (key, name)
                verified.append(dict(account=key, file=name, sha256=digest(src)))
            print(key, "six files identical")
        print(
            tag,
            key,
            summary["annualized_pct"],
            summary["sharpe"],
            summary["max_drawdown_pct"],
        )
    write_csv(out / "controls.csv", verified)


if __name__ == "__main__":
    from argparse import ArgumentParser

    parser = ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--budgets", action="store_true")
    parser.add_argument("--cap-test", action="store_true")
    args = parser.parse_args()
    run(args.data, args.run, budgets=args.budgets, cap_test=args.cap_test)
