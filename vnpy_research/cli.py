"""Command line entry points. Backtest is intentionally network-free."""

import argparse
import json
from datetime import datetime
from pathlib import Path
import sys

from .analytics import summarize
from .analytics.benchmarks import benchmarks, relative
from .batch import Run, compare, run_market
from .config import Config, load_config
from .data import prepare
from .engine import replay
from .portfolio import UnresolvedTerminal
from .reporting import export_market, write_csv, write_json
from .reporting.html import render
from .reporting.matrix import render_matrix


def execute(
    config: Config,
    command: str,
    data: Path,
    output: Path,
    csv_root: Path | None = None,
    refresh: bool = False,
) -> tuple[Path, bool]:
    directory = (
        output / config.raw["name"] / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    )
    directory.mkdir(parents=True)
    write_json(directory / "config.json", config.raw)
    manifest = data / "manifest.json"
    if manifest.is_file():
        from .governance.build import hashes

        release = json.loads(manifest.read_text(encoding="utf8"))
        schema = release.get("schema")
        if schema == 4:
            from .data.pit import verify

            verify(data, release)
        elif schema not in (1, 2, 3) or release["partitions"] != hashes(
            data, "*/*/*/*.parquet"
        ):
            raise ValueError("Governed cache integrity check failed")
        events = hashes(data, "*_actions.csv")
        if (schema in (2, 3) and (not events or events != release.get("events"))) or (
            schema == 1 and events
        ):
            raise ValueError("Corporate action integrity check failed")
        write_json(directory / "data_release.json", release)
    results = []
    runs: list[Run] = []
    quality = []
    for market in config.markets:
        code = market.rules.code
        print(
            f"{code} · {config.start} — {config.end} · {len(market.lots)} 只标的",
            flush=True,
        )
        try:
            history = prepare(
                config, market, data, command != "backtest", csv_root, refresh
            )
        except (KeyError, ValueError, TypeError, OSError) as exc:
            quality.append(
                dict(
                    market=code,
                    symbol="*",
                    interval="-",
                    expected=0,
                    valid=0,
                    tradable=0,
                    coverage=0,
                    longest_gap_days=0,
                    status="BLOCKED",
                    notes=str(exc),
                    missing="",
                    action="check source or supply CSV",
                    splits="",
                    sources="",
                    quality_counts="",
                    conflicts=0,
                )
            )
            print(f"{code} 无法加载：{exc}", file=sys.stderr)
            continue
        quality.extend(history.quality)
        for q in history.quality:
            if q["status"] != "OK":
                print(
                    f"{q['status']} {q['symbol']} {q['interval']}: {q['valid']}/{q['expected']} {q['notes']}"
                )
        if history.blocked or command == "download":
            continue
        try:
            if config.batch:
                runs.extend(run_market(directory, config, market, history))
                continue
            result = replay(market, config.strategy, history)
            curve = benchmarks(market, history)
        except UnresolvedTerminal as exc:
            quality.append(
                dict(
                    history.quality[0],
                    symbol="*",
                    status="BLOCKED",
                    notes=str(exc),
                    missing="",
                    action="verify terminal consideration",
                )
            )
            print(f"{code} 终止对价未核准：{exc}", file=sys.stderr)
            continue
        summary = summarize(result)
        summary.update(relative(summary, curve))
        export_market(directory / code, result, summary)
        if curve:
            write_csv(directory / code / "benchmarks.csv", curve)
        results.append((result, history, summary))
        print(
            f"{code} · 收益 {summary['return_pct']:+.2f}% · 最大回撤 {summary['max_drawdown_pct']:.2f}% · 成交 {summary['fills']}"
        )
    write_csv(directory / "data_quality.csv", quality)
    if config.batch and command != "download":
        comparison = compare(runs, config)
        if comparison:
            write_csv(directory / "comparison.csv", comparison)
        render_matrix(directory, config, runs, comparison, quality)
    elif command != "download":
        if results:
            write_csv(directory / "comparison.csv", [s for _, _, s in results])
        render(directory, config, results, quality)
    return directory, not any(q["status"] == "BLOCKED" for q in quality)


def main() -> int:
    if sys.argv[1:2] == ["govern"]:
        from .governance import main as govern_main

        return govern_main(sys.argv[2:])
    if sys.argv[1:2] == ["universe"]:
        from .universe import main as universe_main

        return universe_main(sys.argv[2:])
    parser = argparse.ArgumentParser(
        prog="vnpy-research",
        description="三市场策略回测；成分表见 vnpy-research universe --help，行情治理见 vnpy-research govern --help",
    )
    parser.add_argument("command", choices=("download", "backtest", "run"))
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--data-dir", type=Path, default=Path("research_data"))
    parser.add_argument("--output-dir", type=Path, default=Path("results"))
    parser.add_argument("--csv-dir", type=Path, help="从本地 CSV 导入，不访问网络")
    parser.add_argument("--refresh", action="store_true", help="重新请求整个区间")
    args = parser.parse_args()
    if args.command == "backtest" and (args.csv_dir or args.refresh):
        parser.error("backtest 仅读取缓存。导入 CSV 或刷新请使用 run / download")
    try:
        config = load_config(args.config)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        parser.error(f"配置错误：{exc}")
    directory, success = execute(
        config, args.command, args.data_dir, args.output_dir, args.csv_dir, args.refresh
    )
    print(f"结果目录：{directory.resolve()}")
    return 0 if success else 1
