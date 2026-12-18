"""Offline weekly random-selection controls for a completed daily Turtle matrix."""

import argparse
import csv
import json
from collections.abc import Iterator
from datetime import date
from hashlib import sha256
from pathlib import Path
from random import Random

import numpy as np

from .analytics import summarize
from .config import PortfolioConfig, TurtleSettings, load_config
from .data import History, prepare
from .engine import Result, replay_steps
from .reporting import write_csv, write_json
from .selectors import Selection
from .strategies import Context, Signal, Turtle

Schedule = dict[date, Selection]


class SharedTurtle(Turtle):
    """Cache the channel event and ATR, never stops, equity or share counts."""

    def __init__(self, settings: TurtleSettings):
        super().__init__(settings)
        self.events: dict[tuple[str, bool], tuple[str, float] | None] = {}
        self.atrs: dict[str, float] = {}

    def on_bar(self, context: Context) -> Signal | None:
        c = context
        if len(c.daily) < self.cfg.history:
            return None
        symbol = c.bar.vt_symbol
        if c.shares and c.bar.close_price <= c.stop:
            event: tuple[str, float] | None = ("fixed_stop", c.stop)
        else:
            key = symbol, bool(c.shares)
            if key not in self.events:
                self.events[key] = self.trigger(list(c.daily), c)
            event = self.events[key]
        if not event:
            return None
        if symbol not in self.atrs:
            self.atrs[symbol] = self.atr(list(c.daily))
        return self.signal(c, event, self.atrs[symbol])


def lockstep(
    market: PortfolioConfig,
    cfg: TurtleSettings,
    history: History,
    schedules: list[Schedule],
) -> Iterator[Result]:
    if not history.daily_only or any(
        len(slots) != 1 for slots in history.sessions.values()
    ):
        raise ValueError("Daily trials only")
    past = history.completed(cfg.history)
    model = SharedTurtle(cfg)
    day_bars: dict = {}
    engines = [
        replay_steps(market, cfg, history, model, s, past, day_bars) for s in schedules
    ]
    for day in sorted(history.sessions):
        history.rebase(past, day)
        model.events.clear()
        model.atrs.clear()
        observations = {
            s: bars[day] for s, bars in history.daily.items() if day in bars
        }
        # As in History.execution_bar, zero-volume observations are not tradable.
        day_bars.clear()
        day_bars.update((s, b) for s, b in observations.items() if b.volume > 0)
        for engine in engines:
            if next(engine) != day:
                raise ValueError("Trial accounts out of sync")
        for s, bar in observations.items():
            past[s].append(bar)
            del past[s][: -cfg.history]
    for engine in engines:
        try:
            next(engine)
        except StopIteration as done:
            yield done.value
        else:
            raise ValueError("Incomplete trial")


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def seed_for(seed: int, code: str, trial: int) -> str:
    return sha256(f"{seed}:{code}:{trial}".encode()).hexdigest()


def draws(
    market: PortfolioConfig, history: History, seeds: list[str], count: int
) -> list[Schedule]:
    generators = [Random(seed) for seed in seeds]
    schedules: list[Schedule] = [{} for _ in seeds]
    active: list[tuple[str, ...]] = [()] * len(seeds)
    first = min(history.sessions)
    previous = max(d for bars in history.daily.values() for d in bars if d < first)
    ended: set[str] = set()
    for day in sorted(history.sessions):
        ended.update(history.terminals.get(day, set()))
        eligible = set(market.eligible(day)) - ended
        refresh = day == first or day.isocalendar()[:2] != previous.isocalendar()[:2]
        if refresh:
            pool = sorted(s for s in eligible if previous in history.daily[s])
            if len(pool) < count:
                raise ValueError(f"Not enough eligible members on {day}")
        for i, rng in enumerate(generators):
            chosen = (
                tuple(sorted(rng.sample(pool, count)))
                if refresh
                else tuple(s for s in active[i] if s in eligible)
            )
            if refresh or chosen != active[i]:
                schedules[i][day] = Selection(day, previous, chosen)
                active[i] = chosen
        previous = day
    return schedules


def load_schedule(path: Path) -> Schedule:
    result = {}
    for row in read(path):
        day = date.fromisoformat(row["effective"])
        result[day] = Selection(
            day,
            date.fromisoformat(row["as_of"]),
            tuple(filter(None, row["symbols"].split(","))),
        )
    return result


def trials(
    config_path: Path,
    source: Path,
    data: Path,
    out: Path,
    runs: int = 100,
    seed: int = 20261216,
    count: int = 10,
) -> None:
    config = load_config(config_path)
    settings = config.experiments[0].strategy
    if not isinstance(settings, TurtleSettings) or any(
        e.strategy != settings or e.selector.frequency != "weekly"
        for e in config.experiments
    ):
        raise ValueError("Expected weekly selectors and a common Turtle configuration")
    release = json.loads((data / "manifest.json").read_text())
    if (
        release.get("schema") != 4
        or release != json.loads((source / "data_release.json").read_text())
        or config.raw != json.loads((source / "config.json").read_text())
        or min(count, runs) < 1
    ):
        raise ValueError("Expected a matching PIT run and positive sample sizes")
    out.mkdir(parents=True)
    write_json(
        out / "experiment.json",
        dict(seed=seed, count=count, runs=runs, config=config.raw, release=release),
    )
    summaries = []
    for market in config.markets:
        code = market.rules.code
        h = prepare(config, market, data, False)
        print(code, "loaded", flush=True)
        seeds = [seed_for(seed, code, i) for i in range(1, runs + 1)]
        schedules = draws(market, h, seeds, count)
        with (out / f"{code}_selections.csv").open(
            "x", encoding="utf-8-sig", newline=""
        ) as f:
            w = csv.writer(f)
            w.writerow(["trial", "effective", "as_of", "symbols"])
            for i, schedule in enumerate(schedules, 1):
                w.writerows(
                    (i, s.effective, s.as_of, ",".join(s.symbols))
                    for s in schedule.values()
                )

        controls = [
            load_schedule(source / code / f"selections_{e.selector_id}.csv")
            for e in config.experiments
        ]
        samples = []
        curves = []
        for n, result in enumerate(lockstep(market, settings, h, controls + schedules)):
            stats = summarize(result)
            curve = result.account.curve
            if n < len(controls):
                exp = config.experiments[n]
                baseline = source / code / exp.key
                old = json.loads((baseline / "summary.json").read_text())
                if any(old[k] != v for k, v in stats.items()) or [
                    float(r["equity"]) for r in read(baseline / "equity_curve.csv")
                ] != [p["equity"] for p in curve]:
                    raise ValueError(f"Control mismatch: {code} {exp.key}")
                summaries.append(dict(selector=exp.selector_id, **stats))
                print(code, exp.key, "verified", flush=True)
                continue
            trial = n - len(controls) + 1
            samples.append(
                dict(
                    trial=trial,
                    seed=seeds[trial - 1],
                    terminal_assumptions=sum(
                        t["exit_reason"].startswith("terminal_assumption")
                        for t in result.account.trades
                    ),
                    **stats,
                )
            )
            curves.append([p["equity"] for p in curve])
        write_csv(out / f"{code}_trials.csv", samples)
        with (out / f"{code}_equity.csv").open(
            "x", encoding="utf-8-sig", newline=""
        ) as f:
            w = csv.writer(f)
            w.writerow(["day", *range(1, runs + 1)])
            for day, values in zip(
                sorted(h.sessions), zip(*curves, strict=True), strict=True
            ):
                w.writerow([day, *values])
        print(code, len(samples), "done", flush=True)
        del h, controls, schedules, curves
    write_csv(out / "strategies.csv", summaries)


METRICS = (
    "return_pct",
    "annualized_pct",
    "max_drawdown_pct",
    "sharpe",
    "average_usage_pct",
    "fills",
    "rejected",
)


def compare(out: Path, *, report: bool = True) -> None:
    """Percentiles on one fixed historical path, not a forecast or a t-test."""
    spec = json.loads((out / "experiment.json").read_text())
    controls = read(out / "strategies.csv")
    selectors = spec["config"]["selectors"]
    stats = []
    rows = []
    for code in spec["config"]["markets"]:
        sample = read(out / f"{code}_trials.csv")
        if len(sample) != spec["runs"] or len({r["seed"] for r in sample}) != len(
            sample
        ):
            raise ValueError("Incomplete or duplicate random trials")
        for metric in METRICS:
            values = [float(r[metric]) for r in sample if r[metric]]
            if not values:
                continue
            stats.append(
                dict(
                    market=code,
                    metric=metric,
                    n=len(values),
                    mean=float(np.mean(values)),
                    **{
                        f"p{p:02}": float(np.percentile(values, p))
                        for p in [0, 5, 25, 50, 75, 95, 100]
                    },
                )
            )
            for row in controls:
                if row["market"] != code or not row[metric]:
                    continue
                x = float(row[metric])
                sel = selectors[row["selector"]]
                below = sum(v < x for v in values)
                rows.append(
                    dict(
                        market=code,
                        selector=row["selector"],
                        same_count=sel.get("top_n") == spec["count"],
                        metric=metric,
                        value=x,
                        delta_median=x - stats[-1]["p50"],
                        random_below=below,
                        n=len(values),
                        upper_tail_plus_one=(len(values) - below + 1)
                        / (len(values) + 1),
                    )
                )
    write_csv(out / "distributions.csv", stats)
    write_csv(out / "comparison.csv", rows)
    if report:
        from .reporting.random import render_random

        render_random(
            out,
            spec,
            stats,
            rows,
            {
                code: read(out / f"{code}_trials.csv")
                for code in spec["config"]["markets"]
            },
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare a completed weekly Turtle matrix with seeded random selections"
    )
    for opt in ("config", "source", "data-dir", "output"):
        parser.add_argument("--" + opt, type=Path, required=True)
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261216)
    parser.add_argument("--count", type=int, default=10)
    args = parser.parse_args()
    trials(
        args.config,
        args.source,
        args.data_dir,
        args.output,
        args.runs,
        args.seed,
        args.count,
    )
    compare(args.output)
    print(args.output.resolve())


if __name__ == "__main__":
    main()
