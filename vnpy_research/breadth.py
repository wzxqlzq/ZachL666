"""Frozen nested random candidate pools and compatible daily Turtle experiments."""

from __future__ import annotations
import argparse
import csv
import json
from collections.abc import Iterator
from dataclasses import asdict, replace
from datetime import date
from hashlib import sha256
from pathlib import Path
from random import Random
from statistics import mean, median

from .analytics import summarize
from .config import Config, PortfolioConfig, TurtleSettings, load_config
from .data import History, prepare
from .random_control import Schedule, lockstep, read, seed_for
from .reporting import write_csv, write_json
from .selectors import Selection

SIZES = (5, 10, 20, 30, 50)
VERSION = "pit-weekly-v1"
MANIFEST_SHA256 = "b4cb93f0c64a92c6b619bcec2e30771999721231bedbb6f22e1c5ab2a2b04756"
ANCHOR_SHA256 = "a7ad3d4593177eece13fa53dade6e367dab8e038ac476bbcb03cb65227b7e2f2"


def weeks(
    market: PortfolioConfig, h: History
) -> Iterator[tuple[date, date, tuple[str, ...], bool]]:
    first = min(h.sessions)
    previous = max(d for bars in h.daily.values() for d in bars if d < first)
    ended: set[str] = set()
    for day in sorted(h.sessions):
        ended.update(h.terminals.get(day, set()))
        refresh = day == first or day.isocalendar()[:2] != previous.isocalendar()[:2]
        eligible = set(market.eligible(day)) - ended
        if refresh:
            eligible = {s for s in eligible if previous in h.daily[s]}
        yield day, previous, tuple(sorted(eligible)), refresh
        previous = day


def nest(
    pool: tuple[str, ...], anchor: tuple[str, ...], key: str, limit: int
) -> tuple[str, ...]:
    # Never truncate a sorted CSV (that would bias small portfolios towards low tickers).
    keep = set(anchor)
    if (
        len(keep) != len(anchor)
        or not keep.issubset(pool)
        or not len(anchor) <= limit <= len(pool)
    ):
        raise ValueError("Invalid anchor or insufficient weekly universe")
    rng = Random(key)
    return (
        *rng.sample(sorted(keep), len(keep)),
        *rng.sample([s for s in pool if s not in keep], limit - len(keep)),
    )


def project(
    calendar: list[tuple[date, date, tuple[str, ...], bool]],
    rankings: dict[date, tuple[str, ...]],
    size: int,
) -> Schedule:
    active: tuple[str, ...] = ()
    schedule: Schedule = {}
    for d, prior, universe, refresh in calendar:
        if refresh:
            selected = tuple(sorted(rankings[d][:size]))
        else:
            allowed = set(universe)
            selected = tuple(s for s in active if s in allowed)
        if refresh or selected != active:
            schedule[d] = Selection(d, prior, selected)
        active = selected
    return schedule


def frozen_calendar(
    market: PortfolioConfig, h: History
) -> list[tuple[date, date, tuple[str, ...], bool]]:
    # Only refreshes and exclusions can change an already-drawn basket.
    return [
        row
        for row in weeks(market, h)
        if row[3] or row[0] in market.membership or row[0] in h.terminals
    ]


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def extend(
    source: Path, out: Path, market: PortfolioConfig, h: History, seeds: list[str]
) -> None:
    code = market.rules.code
    cal = frozen_calendar(market, h)
    with (
        (source / f"{code}_selections.csv").open(encoding="utf-8-sig") as old,
        (out / f"{code}_rankings.csv").open(
            "x", encoding="utf-8-sig", newline=""
        ) as dst,
    ):
        reader = iter(csv.DictReader(old))
        writer = csv.writer(dst)
        writer.writerow(["trial", "effective", "as_of", "ranking"])
        for i, seed in enumerate(seeds, 1):
            rng = Random(seed)
            last: tuple[str, ...] = ()
            for day, prev, pool, refresh in cal:
                if refresh:
                    anchor = tuple(sorted(rng.sample(pool, 10)))
                    rank = nest(pool, anchor, f"{VERSION}:{seed}:{day}", max(SIZES))
                    writer.writerow([i, day, prev, ",".join(rank)])
                else:
                    anchor = tuple(s for s in last if s in pool)
                    if last == anchor:
                        continue
                row = next(reader, None)
                if not row or (
                    row["trial"],
                    row["effective"],
                    row["as_of"],
                    row["symbols"],
                ) != (str(i), str(day), str(prev), ",".join(anchor)):
                    raise ValueError(f"Anchor mismatch {code} {i} {day}")
                last = anchor
        if next(reader, None):
            raise ValueError("Extra anchor rows")


def plans(
    root: Path, market: PortfolioConfig, h: History, size: int, runs: int
) -> list[Schedule]:
    symbols = {s: s for s in market.lots}
    calendar = frozen_calendar(market, h)
    schedules = []
    with (root / f"{market.rules.code}_rankings.csv").open(encoding="utf-8-sig") as f:
        reader = iter(csv.DictReader(f))
        for i in range(1, runs + 1):
            rankings = {}
            for day, prev, pool, refresh in calendar:
                if refresh:
                    row = next(reader)
                    if (row["trial"], row["effective"], row["as_of"]) != (
                        str(i),
                        str(day),
                        str(prev),
                    ):
                        raise ValueError("Invalid weekly sequence")
                    ranked = row["ranking"].split(",")
                    if (
                        len(ranked) != max(SIZES)
                        or len(set(ranked)) != len(ranked)
                        or not set(ranked).issubset(pool)
                    ):
                        raise ValueError("Invalid or ineligible frozen ranking")
                    rankings[day] = tuple(symbols[s] for s in ranked[:size])
            schedules.append(project(calendar, rankings, size))
        if next(reader, None):
            raise ValueError("Unexpected rankings")
    return schedules


def simulate(
    source: Path,
    out: Path,
    market: PortfolioConfig,
    h: History,
    cfg: TurtleSettings,
    size: int,
    seeds: list[str],
) -> None:
    code = market.rules.code
    schedules = plans(out, market, h, size, len(seeds))
    curves = []
    trials = []
    for i, result in enumerate(lockstep(market, cfg, h, schedules), 1):
        stats = summarize(result)
        trials.append(
            dict(
                trial=i,
                seed=seeds[i - 1],
                terminal_assumptions=sum(
                    t["exit_reason"].startswith("terminal_assumption")
                    for t in result.account.trades
                ),
                **stats,
            )
        )
        curves.append([r["equity"] for r in result.account.curve])
    write_csv(out / f"{code}_{size}_trials.csv", trials)
    with (out / f"{code}_{size}_equity.csv").open(
        "x", encoding="utf-8-sig", newline=""
    ) as f:
        writer = csv.writer(f)
        writer.writerow(["day", *range(1, len(seeds) + 1)])
        for day, values in zip(
            sorted(h.sessions), zip(*curves, strict=True), strict=True
        ):
            writer.writerow([day, *values])
    if size == 10:
        for name in ("trials", "equity"):
            if digest(out / f"{code}_10_{name}.csv") != digest(
                source / f"{code}_{name}.csv"
            ):
                raise ValueError(f"Failed parity {code} {name}")
    print(code, size, "complete", flush=True)


def build(config: Config, source: Path, data: Path, out: Path) -> None:
    prior = json.loads((source / "experiment.json").read_text())
    if (
        digest(source / "experiment.json") != ANCHOR_SHA256
        or prior["config"] != config.raw
        or prior["count"] != 10
        or prior["runs"] != 100
        or prior["release"] != json.loads((data / "manifest.json").read_text())
    ):
        raise ValueError("Use the identical 10-stock PIT run")
    cfg = config.experiments[0].strategy
    if not isinstance(cfg, TurtleSettings) or any(
        e.strategy != cfg for e in config.experiments
    ):
        raise ValueError("Only one Turtle profile is supported")
    out.mkdir(parents=True)
    for market in config.markets:
        code = market.rules.code
        seeds = [seed_for(prior["seed"], code, i) for i in range(1, prior["runs"] + 1)]
        h = prepare(config, market, data, False)
        if h.blocked:
            raise ValueError("Insufficient price data")
        extend(source, out, market, h, seeds)
        print(code, "anchor verified", flush=True)
        for size in (10, 5, 20, 30, 50):
            simulate(source, out, market, h, cfg, size, seeds)
        del h
    write_json(
        out / "manifest.json",
        dict(
            version=VERSION,
            sizes=SIZES,
            anchor=digest(source / "experiment.json"),
            experiment=prior,
            files={p.name: digest(p) for p in sorted(out.glob("*.csv"))},
        ),
    )


def verify(config: Config, data: Path, root: Path) -> dict:
    """Refuse to score a different market, data, date range or trading policy."""
    if digest(root / "manifest.json") != MANIFEST_SHA256:
        raise ValueError("Unknown or modified baseline manifest")
    manifest: dict = json.loads((root / "manifest.json").read_text())
    prior = manifest["experiment"]
    raw = prior["config"]
    if (
        manifest["version"] != VERSION
        or manifest["anchor"] != ANCHOR_SHA256
        or tuple(manifest["sizes"]) != SIZES
        or prior["runs"] != 100
    ):
        raise ValueError("Unknown baseline version")
    if prior["release"] != json.loads((data / "manifest.json").read_text()):
        raise ValueError("PIT release mismatch")
    if any(config.raw[k] != raw[k] for k in ("interval", "start", "end")):
        raise ValueError("Incompatible dates or interval")
    if any(
        raw["markets"].get(code) != spec for code, spec in config.raw["markets"].items()
    ):
        raise ValueError(
            "Incompatible membership, account, terminal policy or execution"
        )
    if config.warmup != 120 or any(
        asdict(e.strategy) != raw["strategies"]["turtle"]
        or e.selector.frequency != "weekly"
        for e in config.experiments
    ):
        raise ValueError(
            "Use weekly selection and the baseline Turtle rules and warmup"
        )
    files = manifest["files"]
    for code in config.raw["markets"]:
        for name in [
            f"{code}_rankings.csv",
            *(
                f"{code}_{s}_{suffix}.csv"
                for s in SIZES
                for suffix in ("equity", "trials")
            ),
        ]:
            if files.get(name) != digest(root / name):
                raise ValueError(f"Corrupt or missing frozen file: {name}")
    return manifest


def strategy_plans(
    config: Config, market: PortfolioConfig, h: History
) -> dict[tuple[str, int], Schedule]:
    """Share one walk through the data, including point-in-time corporate actions."""
    from .config import RankSettings, TrendSettings
    from .selectors import Ranked, Trend, Selector

    models: dict[str, Selector] = {}
    history_sizes = {}
    for e in config.experiments:
        sel = e.selector
        if isinstance(sel, RankSettings):
            model: Selector = Ranked(replace(sel, top_n=max(SIZES)))
        elif isinstance(sel, TrendSettings):
            model = Trend(replace(sel, top_n=max(SIZES)))
        else:
            continue
        models[e.selector_id] = model
        history_sizes[e.selector_id] = sel.history
    if not models:
        raise ValueError("At least one ranked or trend selector is required")
    calendar = frozen_calendar(market, h)
    rankings: dict[str, dict[date, tuple[str, ...]]] = {key: {} for key in models}
    windows = max(history_sizes.values())
    completed = h.completed(windows)
    refresh = {d: (prior, pool) for d, prior, pool, weekly in calendar if weekly}
    for day in sorted(h.sessions):
        if day in refresh:
            prior, pool = refresh[day]
            snapshot = {s: tuple(completed[s]) for s in pool}
            for key, selector in models.items():
                ranking = selector.select(prior, snapshot)
                if (
                    len(ranking) != len(set(ranking))
                    or not set(ranking) <= snapshot.keys()
                ):
                    raise ValueError("Invalid ranking")
                rankings[key][day] = ranking
        h.rebase(completed, day)
        h.complete(completed, day, windows)
    return {
        (key, size): project(calendar, rows, size)
        for key, rows in rankings.items()
        for size in SIZES
    }


def random_stats(
    code: str, root: Path, seed: int
) -> tuple[dict[int, list[dict]], list[dict]]:
    import numpy as np

    groups = {n: read(root / f"{code}_{n}_trials.csv") for n in SIZES}
    rows = []
    for n, trials in groups.items():
        if len(trials) != 100 or any(
            row["market"] != code
            or row["seed"] != seed_for(seed, code, i)
            or int(row["trial"]) != i
            for i, row in enumerate(trials, 1)
        ):
            raise ValueError("Missing or unpaired trial")
        for metric in (
            "return_pct",
            "annualized_pct",
            "max_drawdown_pct",
            "sharpe",
            "average_usage_pct",
            "fills",
            "rejected",
        ):
            x = np.array([float(r[metric]) for r in trials])
            base = np.array([float(r[metric]) for r in groups[10]])
            rows.append(
                dict(
                    market=code,
                    size=n,
                    metric=metric,
                    mean=float(np.mean(x)),
                    p05=float(np.percentile(x, 5)),
                    median=float(np.median(x)),
                    p95=float(np.percentile(x, 95)),
                    above_10=int((x > base).sum()),
                    median_diff_10=float(np.median(x - base)),
                )
            )
    return groups, rows


def score(stats: dict, trials: list[dict]) -> dict:
    out = {}
    for k in ("return_pct", "max_drawdown_pct", "sharpe"):
        values = [float(t[k]) for t in trials]
        out[k + "_delta"] = stats[k] - median(values) if stats[k] is not None else None
        out[k + "_wins"] = (
            sum(v < stats[k] for v in values) if stats[k] is not None else None
        )
    return out


def segments(initial: float, split: float, final: float) -> tuple[float, float]:
    """Cumulative returns either side of the last close before 2022, without resetting."""
    return (split / initial - 1) * 100, (final / split - 1) * 100


def split_controls(
    root: Path, code: str, n: int, initial: float
) -> list[tuple[float, float]]:
    with (root / f"{code}_{n}_equity.csv").open(encoding="utf-8-sig") as stream:
        rows = csv.reader(stream)
        next(rows)
        boundary = []
        for row in rows:
            if row[0] < "2022-01-01":
                boundary = row[1:]
        return [
            segments(initial, float(mid), float(end))
            for mid, end in zip(boundary, row[1:], strict=True)
        ]


def split_score(
    curve: list[dict], initial: float, controls: list[tuple[float, float]]
) -> dict:
    mid = next(p["equity"] for p in reversed(curve) if p["time"].year < 2022)
    returns = segments(initial, mid, curve[-1]["equity"])
    out = {}
    for i, name in enumerate(("pre2022", "since2022")):
        values = [pair[i] for pair in controls]
        out[name + "_pct"] = returns[i]
        out[name + "_random_median"] = median(values)
        out[name + "_wins"] = sum(v < returns[i] for v in values)
    return out


def evaluate(config: Config, data: Path, root: Path, out: Path) -> None:
    manifest = verify(config, data, root)
    cfg = config.experiments[0].strategy
    if not isinstance(cfg, TurtleSettings):
        raise ValueError("Requires Turtle")
    out.mkdir(parents=True)
    write_json(out / "config.json", config.raw)
    write_json(
        out / "baseline.json",
        dict(
            version=VERSION,
            manifest_sha256=digest(root / "manifest.json"),
            files=manifest["files"],
        ),
    )
    comparison = []
    distribution = []
    for market in config.markets:
        code = market.rules.code
        groups, rows = random_stats(code, root, manifest["experiment"]["seed"])
        periods = {n: split_controls(root, code, n, market.initial_cash) for n in SIZES}
        distribution.extend(rows)
        h = prepare(config, market, data, False)
        if h.blocked:
            raise ValueError("Insufficient price data")
        folder = out / code
        folder.mkdir()
        write_csv(folder / "quality.csv", h.quality)
        calendar = frozen_calendar(market, h)
        schedules = strategy_plans(config, market, h)
        print(code, "scheduled", flush=True)
        for (key, n), result in zip(
            schedules, lockstep(market, cfg, h, list(schedules.values())), strict=True
        ):
            schedule = schedules[key, n]
            weeks = [len(schedule[d].symbols) for d, _, _, weekly in calendar if weekly]
            stats = summarize(result)
            comparison.append(
                dict(
                    selector=key,
                    size=n,
                    weekly_mean=mean(weeks),
                    short_weeks=sum(x < n for x in weeks),
                    weeks=len(weeks),
                    terminal_assumptions=sum(
                        t["exit_reason"].startswith("terminal_assumption")
                        for t in result.account.trades
                    ),
                    **stats,
                    **score(stats, groups[n]),
                    **split_score(
                        result.account.curve, market.initial_cash, periods[n]
                    ),
                )
            )
            from .reporting import export_market

            sub = folder / f"{key}_{n}"
            export_market(sub, result, stats)
            write_csv(
                sub / "selections.csv",
                [
                    dict(
                        effective=s.effective,
                        as_of=s.as_of,
                        count=len(s.symbols),
                        symbols=",".join(s.symbols),
                    )
                    for s in schedule.values()
                ],
            )
        del h, schedules
    write_csv(out / "comparison.csv", comparison)
    write_csv(out / "random_summary.csv", distribution)
    from .reporting.breadth import render_breadth

    render_breadth(out, comparison, distribution, VERSION)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Frozen random weekly benchmarks and candidate pool size experiments"
    )
    parser.add_argument("action", choices=["freeze", "evaluate"])
    parser.add_argument(
        "--config", type=Path, default=Path("examples/turtle_selectors.json")
    )
    parser.add_argument(
        "--data-dir", type=Path, default=Path("research_data/pit_cn_us_20261216")
    )
    parser.add_argument(
        "--baseline", type=Path, default=Path("research_data/random_pit_weekly_v1")
    )
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    config = load_config(args.config)
    if args.action == "freeze":
        if not args.source:
            parser.error("freeze requires --source (original random 10 run)")
        build(config, args.source, args.data_dir, args.baseline)
    else:
        if not args.output:
            parser.error("evaluate requires --output (a new folder)")
        evaluate(config, args.data_dir, args.baseline, args.output)


if __name__ == "__main__":
    main()
