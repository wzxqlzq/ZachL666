"""Cross selectors and traders without sharing any mutable trading state."""

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .analytics import summarize
from .analytics.benchmarks import benchmarks, relative
from .config import Config, PortfolioConfig
from .data import History
from .engine import replay
from .reporting import export_market, write_csv
from .selectors import Selection, build_schedule


@dataclass
class Run:
    summary: dict
    daily: dict[str, float]
    trades: list[dict]
    benchmark: list[dict] = field(default_factory=list)


def run_market(
    directory: Path, config: Config, market: PortfolioConfig, history: History
) -> list[Run]:
    code = market.rules.code
    market_dir = directory / code
    market_dir.mkdir()
    curve = benchmarks(market, history)
    if curve:
        write_csv(market_dir / "benchmarks.csv", curve)
    schedules: dict[str, dict[date, Selection]] = {}
    results: list[Run] = []
    for pair in config.experiments:
        selector = pair.selector_id
        if selector not in schedules:
            schedule = build_schedule(pair.selector, history, market=market)
            schedules[selector] = schedule
            write_csv(
                market_dir / f"selections_{selector}.csv",
                [
                    dict(
                        selector=selector,
                        as_of=item.as_of,
                        effective=item.effective,
                        count=len(item.symbols),
                        symbols=",".join(item.symbols),
                    )
                    for item in schedule.values()
                ],
            )
        result = replay(market, pair.strategy, history, schedule=schedules[selector])
        summary = dict(
            selector=selector,
            strategy=pair.strategy_id,
            combination=pair.key,
            **summarize(result),
        )
        summary.update(relative(summary, curve))
        daily = {
            str(p["time"].date()): p["equity"] / market.initial_cash
            for p in result.account.curve
        }
        results.append(Run(summary, daily, result.account.trades, curve))
        export_market(market_dir / pair.key, result, summary)
        print(
            f"{code} · {pair.key} · 收益 {summary['return_pct']:+.2f}% · 回撤 {summary['max_drawdown_pct']:.2f}% · 成交 {summary['fills']}"
        )
    return results


def compare(runs: list[Run], config: Config) -> list[dict]:
    """Differences hold the other axis and the market constant. Missing pairs stay blank."""
    values = {
        (r.summary["market"], r.summary["selector"], r.summary["strategy"]): r.summary
        for r in runs
    }
    first = config.experiments[0]
    rows = []
    for (market, selector, strategy), summary in values.items():
        row = summary.copy()
        for axis, baseline in [
            ("selector", values.get((market, first.selector_id, strategy))),
            ("strategy", values.get((market, selector, first.strategy_id))),
        ]:
            row[f"{axis}_baseline"] = baseline["combination"] if baseline else None
            for metric in ("return_pct", "max_drawdown_pct", "sharpe"):
                base = baseline[metric] if baseline is not None else None
                row[f"{axis}_delta_{metric}"] = (
                    summary[metric] - base
                    if base is not None and summary[metric] is not None
                    else None
                )
        rows.append(row)
    return rows
