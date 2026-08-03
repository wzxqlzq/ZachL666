from __future__ import annotations

import argparse
import csv
from datetime import datetime
from pathlib import Path

from backtest.reporting import write_backtest_output
from backtest.system import (
    build_selector_for_bars,
    load_bars_for_symbols_with_history,
    run_selector_strategy_backtest,
    write_selection_snapshots,
)
from backtest.types import BacktestConfig, BacktestResult
from historical_market_cap import (
    AkshareHistoricalMarketCapProvider,
    CachedHistoricalMarketCapProvider,
    HistoricalMarketCapStore,
)
from selector_factory import resolve_selector_profile
from selector_strategy_backtest import _load_backtest_universe, load_runtime_config, parse_date


COMPARISON_FIELDS = [
    "profile",
    "selector_type",
    "universe_symbols",
    "missing_bars",
    "weekly_selection_runs",
    "avg_weekly_preselection_count",
    "avg_weekly_selected_count",
    "max_weekly_selected_count",
    "ever_selected_count",
    "trade_calendar_days",
    "trade_count",
    "open_positions_count",
    "total_return",
    "annualized_return",
    "max_drawdown",
    "win_rate",
    "profit_factor",
    "avg_holding_days",
    "ending_equity",
    "output_dir",
]


def main() -> None:
    args = parse_args()
    config = load_runtime_config(args.config)
    selector_settings = config.get("selector", {})
    profiles = resolve_selector_profiles(args.selector_profiles, selector_settings)
    start_date = parse_date(args.start_date)
    end_date = parse_date(args.end_date)
    backtest_config = build_backtest_config(args, config.get("strategy", {}))
    comparison_dir = _next_output_dir(Path(args.output_dir))
    market_cap_provider = build_market_cap_provider(args)

    rows: list[dict[str, object]] = []
    for profile_name in profiles:
        print(f"[profile] {profile_name} started")
        row = run_profile_comparison(
            profile_name=profile_name,
            selector_settings=selector_settings,
            backtest_config=backtest_config,
            offline_root=args.offline_root,
            start_date=start_date,
            end_date=end_date,
            probe_symbol=args.probe_symbol,
            universe_csv_override=args.universe_csv,
            prefilter_market_cap=args.market_cap_mode == "current",
            market_cap_provider=market_cap_provider,
            comparison_dir=comparison_dir,
        )
        rows.append(row)
        print(
            "[profile] "
            f"{profile_name} done total_return={_pct(row['total_return'])} "
            f"max_drawdown={_pct(row['max_drawdown'])} trades={row['trade_count']}"
        )

    comparison_path = comparison_dir / "comparison.csv"
    write_comparison_csv(comparison_path, rows)
    report_path = comparison_dir / "report.md"
    write_report(
        report_path,
        rows,
        start_date=args.start_date,
        end_date=args.end_date,
        selector_profiles=profiles,
        market_cap_mode=args.market_cap_mode,
    )
    print(f"profiles={len(rows)}")
    print(f"comparison_csv={comparison_path}")
    print(f"report={report_path}")
    print(f"output_dir={comparison_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--offline-root", default="data/offline")
    parser.add_argument(
        "--selector-profiles",
        nargs="*",
        default=None,
        help="profile names to compare; accepts space-separated names, comma-separated names, or 'all'",
    )
    parser.add_argument("--universe-csv", default=None)
    parser.add_argument("--market-cap-mode", choices=["current", "historical"], default="current")
    parser.add_argument("--historical-market-cap-root", default="data/offline/historical_market_caps")
    parser.add_argument("--refresh-historical-market-caps", action="store_true")
    parser.add_argument("--probe-symbol", default="000001.SZ")
    parser.add_argument("--output-dir", default="backtests/selector_strategy_compare")
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--initial-cash", type=float)
    parser.add_argument("--entry-window", type=int)
    parser.add_argument("--exit-window", type=int)
    parser.add_argument("--atr-window", type=int)
    parser.add_argument("--risk-per-trade", type=float)
    parser.add_argument("--lot-size", type=int)
    parser.add_argument("--stop-atr-multiple", type=float)
    parser.add_argument("--commission-rate", type=float, default=0.0)
    parser.add_argument("--slippage-bps", type=float, default=0.0)
    return parser.parse_args()


def resolve_selector_profiles(raw_profiles: list[str] | None, selector_settings: dict[str, object]) -> list[str]:
    profiles = selector_settings.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("selector.profiles must be a non-empty object")

    requested = _split_profile_args(raw_profiles)
    if not requested or requested == ["all"]:
        return list(profiles.keys())

    missing = [profile for profile in requested if profile not in profiles]
    if missing:
        raise ValueError(f"selector profile not found: {', '.join(missing)}")
    return requested


def _split_profile_args(raw_profiles: list[str] | None) -> list[str]:
    if raw_profiles is None:
        return []
    profiles: list[str] = []
    for item in raw_profiles:
        profiles.extend(part.strip() for part in item.split(",") if part.strip())
    return profiles


def build_backtest_config(args: argparse.Namespace, strategy_config: dict[str, object]) -> BacktestConfig:
    return BacktestConfig(
        initial_cash=args.initial_cash if args.initial_cash is not None else float(strategy_config.get("account_equity", 1_000_000)),
        entry_window=args.entry_window if args.entry_window is not None else int(strategy_config.get("entry_window", 55)),
        exit_window=args.exit_window if args.exit_window is not None else int(strategy_config.get("exit_window", 20)),
        atr_window=args.atr_window if args.atr_window is not None else int(strategy_config.get("atr_window", 20)),
        risk_per_trade=(
            args.risk_per_trade if args.risk_per_trade is not None else float(strategy_config.get("risk_per_trade", 0.01))
        ),
        lot_size=args.lot_size if args.lot_size is not None else int(strategy_config.get("lot_size", 100)),
        stop_atr_multiple=(
            args.stop_atr_multiple if args.stop_atr_multiple is not None else float(strategy_config.get("stop_atr_multiple", 2.0))
        ),
        commission_rate=args.commission_rate,
        slippage_bps=args.slippage_bps,
    )


def build_market_cap_provider(args: argparse.Namespace):
    if args.market_cap_mode != "historical":
        return None
    return CachedHistoricalMarketCapProvider(
        HistoricalMarketCapStore(args.historical_market_cap_root),
        AkshareHistoricalMarketCapProvider(period="近十年"),
        refresh=args.refresh_historical_market_caps,
    )


def run_profile_comparison(
    *,
    profile_name: str,
    selector_settings: dict[str, object],
    backtest_config: BacktestConfig,
    offline_root: str,
    start_date,
    end_date,
    probe_symbol: str,
    universe_csv_override: str | None,
    prefilter_market_cap: bool,
    market_cap_provider,
    comparison_dir: Path,
) -> dict[str, object]:
    resolved_profile_name, definition = resolve_selector_profile(selector_settings, profile_name=profile_name)
    selector_type = str(definition.get("type") or "").strip()
    _, universe, universe_csv_path, csv_path = _load_backtest_universe(
        selector_settings,
        profile_name=resolved_profile_name,
        as_of=end_date,
        universe_csv_override=universe_csv_override,
        prefilter_market_cap=prefilter_market_cap,
    )
    bars_by_symbol, missing = load_bars_for_symbols_with_history(
        [candidate.symbol for candidate in universe],
        offline_root,
        end_date,
    )
    eligible_universe = [candidate for candidate in universe if candidate.symbol in bars_by_symbol]
    selector = build_selector_for_bars(
        selector_settings=selector_settings,
        bars_by_symbol=bars_by_symbol,
        profile_name=resolved_profile_name,
        universe_csv_path=universe_csv_path,
        csv_path=csv_path,
        market_cap_provider=market_cap_provider,
    )
    run = run_selector_strategy_backtest(
        universe_candidates=eligible_universe,
        bars_by_symbol=bars_by_symbol,
        selector=selector,
        config=backtest_config,
        start_date=start_date,
        end_date=end_date,
        probe_symbol=probe_symbol,
    )
    run.result.missing_symbols = sorted(missing)

    profile_dir = write_backtest_output(run.result, comparison_dir / _safe_path_name(resolved_profile_name))
    write_selection_snapshots(profile_dir / "weekly_selections.csv", run.selection_snapshots)
    return build_comparison_row(
        profile_name=resolved_profile_name,
        selector_type=selector_type,
        result=run.result,
        output_dir=profile_dir,
    )


def build_comparison_row(
    *,
    profile_name: str,
    selector_type: str,
    result: BacktestResult,
    output_dir: Path,
) -> dict[str, object]:
    summary = result.summary
    return {
        "profile": profile_name,
        "selector_type": selector_type,
        "universe_symbols": summary.get("symbols_count"),
        "missing_bars": len(result.missing_symbols),
        "weekly_selection_runs": summary.get("weekly_selection_runs"),
        "avg_weekly_preselection_count": summary.get("avg_weekly_preselection_count"),
        "avg_weekly_selected_count": summary.get("avg_weekly_selected_count"),
        "max_weekly_selected_count": summary.get("max_weekly_selected_count"),
        "ever_selected_count": summary.get("ever_selected_count"),
        "trade_calendar_days": summary.get("trade_calendar_days"),
        "trade_count": summary.get("trade_count"),
        "open_positions_count": summary.get("open_positions_count"),
        "total_return": summary.get("total_return"),
        "annualized_return": summary.get("annualized_return"),
        "max_drawdown": summary.get("max_drawdown"),
        "win_rate": summary.get("win_rate"),
        "profit_factor": summary.get("profit_factor"),
        "avg_holding_days": summary.get("avg_holding_days"),
        "ending_equity": summary.get("ending_equity"),
        "output_dir": str(output_dir),
    }


def write_comparison_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COMPARISON_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def write_report(
    path: Path,
    rows: list[dict[str, object]],
    *,
    start_date: str,
    end_date: str,
    selector_profiles: list[str],
    market_cap_mode: str,
) -> None:
    lines = [
        "# Selector Strategy Backtest Report",
        "",
        f"- Period: `{start_date}` to `{end_date}`",
        f"- Selector profiles: `{', '.join(selector_profiles)}`",
        f"- Market cap mode: `{market_cap_mode}`",
        "",
        "## Summary",
        "",
        "| Profile | Type | Total Return | Annualized | Max Drawdown | Trades | Open | Win Rate | Profit Factor | Avg Weekly Selected | Ending Equity |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            "| "
            + " | ".join(
                [
                    str(row["profile"]),
                    str(row["selector_type"]),
                    _pct(row["total_return"]),
                    _pct(row["annualized_return"]),
                    _pct(row["max_drawdown"]),
                    str(row["trade_count"] or ""),
                    str(row["open_positions_count"] or ""),
                    _pct(row["win_rate"]),
                    _number(row["profit_factor"]),
                    _number(row["avg_weekly_selected_count"]),
                    _money(row["ending_equity"]),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## Output Files",
            "",
        ]
    )
    for row in rows:
        lines.append(f"- `{row['profile']}`: `{row['output_dir']}`")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _next_output_dir(base_dir: Path) -> Path:
    base_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    target = base_dir / stamp
    if not target.exists():
        target.mkdir(parents=True)
        return target
    suffix = 1
    while True:
        candidate = base_dir / f"{stamp}_{suffix:02d}"
        if not candidate.exists():
            candidate.mkdir(parents=True)
            return candidate
        suffix += 1


def _safe_path_name(value: str) -> str:
    return "".join(char if char.isalnum() or char in {"-", "_", "."} else "_" for char in value)


def _pct(value: object) -> str:
    if value is None or value == "":
        return "-"
    return f"{float(value) * 100:.2f}%"


def _number(value: object) -> str:
    if value is None or value == "":
        return "-"
    return f"{float(value):.2f}"


def _money(value: object) -> str:
    if value is None or value == "":
        return "-"
    return f"{float(value):,.2f}"


if __name__ == "__main__":
    main()
