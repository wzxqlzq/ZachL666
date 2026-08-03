from __future__ import annotations

import argparse
from datetime import date, datetime

from backtest.reporting import write_backtest_output
from backtest.system import (
    build_selector_for_bars,
    load_bars_for_symbols_with_history,
    load_selection_universe,
    run_selector_strategy_backtest,
    write_selection_snapshots,
)
from backtest.types import BacktestConfig
from main import apply_env_overrides, deep_merge, load_dotenv, load_json
from selector_factory import build_selector_from_settings, resolve_selector_profile


def main() -> None:
    args = parse_args()
    config = load_runtime_config(args.config)
    selector_settings = config.get("selector", {})
    end_date = parse_date(args.end_date)
    profile_name, universe, universe_csv_path, csv_path = _load_backtest_universe(
        selector_settings,
        profile_name=args.selector_profile,
        as_of=end_date,
        universe_csv_override=args.universe_csv,
    )
    strategy_config = config.get("strategy", {})
    bars_by_symbol, missing = load_bars_for_symbols_with_history(
        [candidate.symbol for candidate in universe],
        args.offline_root,
        end_date,
    )
    eligible_universe = [candidate for candidate in universe if candidate.symbol in bars_by_symbol]
    selector = build_selector_for_bars(
        selector_settings=selector_settings,
        bars_by_symbol=bars_by_symbol,
        profile_name=profile_name,
        universe_csv_path=universe_csv_path,
        csv_path=csv_path,
    )
    backtest_config = BacktestConfig(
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
    run = run_selector_strategy_backtest(
        universe_candidates=eligible_universe,
        bars_by_symbol=bars_by_symbol,
        selector=selector,
        config=backtest_config,
        start_date=parse_date(args.start_date),
        end_date=end_date,
        probe_symbol=args.probe_symbol,
    )
    run.result.missing_symbols = sorted(missing)
    output_dir = write_backtest_output(run.result, args.output_dir)
    write_selection_snapshots(output_dir / "weekly_selections.csv", run.selection_snapshots)

    summary = run.result.summary
    print(f"universe_symbols={summary['symbols_count']}")
    print(f"missing_bars={len(run.result.missing_symbols)}")
    print(f"weekly_selection_runs={summary['weekly_selection_runs']}")
    print(f"avg_weekly_preselection_count={float(summary['avg_weekly_preselection_count']):.2f}")
    print(f"avg_weekly_selected_count={float(summary['avg_weekly_selected_count']):.2f}")
    print(f"ever_selected_count={summary['ever_selected_count']}")
    print(f"trade_calendar_days={summary['trade_calendar_days']}")
    print(f"trades={summary['trade_count']}")
    print(f"open_positions={summary['open_positions_count']}")
    print(f"total_return={_pct(summary['total_return'])}")
    print(f"annualized_return={_pct(summary['annualized_return'])}")
    print(f"max_drawdown={_pct(summary['max_drawdown'])}")
    print(f"win_rate={_pct(summary['win_rate'])}")
    print(f"ending_equity={float(summary['ending_equity'] or 0.0):.2f}")
    print(f"output_dir={output_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--offline-root", default="data/offline")
    parser.add_argument("--selector-profile", default=None)
    parser.add_argument("--universe-csv", default=None)
    parser.add_argument("--probe-symbol", default="000001.SZ")
    parser.add_argument("--output-dir", default="backtests/selector_strategy")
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


def parse_date(raw: str) -> date:
    return datetime.strptime(raw, "%Y-%m-%d").date()


def load_runtime_config(config_path: str) -> dict:
    load_dotenv()
    base = load_json("config.example.json")
    from pathlib import Path

    config_file = Path(config_path)
    if config_file.exists():
        config = deep_merge(base, load_json(str(config_file)))
    elif config_file.name == "config.json":
        config = base
    else:
        raise FileNotFoundError(f"config file not found: {config_path}")
    apply_env_overrides(config)
    return config


def _load_backtest_universe(
    selector_settings: dict[str, object],
    *,
    profile_name: str | None,
    as_of: date,
    universe_csv_override: str | None,
    prefilter_market_cap: bool = True,
) -> tuple[str, list, str | None, str | None]:
    resolved_profile_name, definition = resolve_selector_profile(selector_settings, profile_name=profile_name)
    selector_type = str(definition.get("type") or "").strip()
    raw_config = definition.get("config", {})
    if not isinstance(raw_config, dict):
        raise ValueError(f"selector profile {resolved_profile_name!r} config must be an object")
    profile_config = dict(raw_config)

    if selector_type in {"rule_based", "rule_based_ma_guard"}:
        universe_csv_path = universe_csv_override or str(profile_config.get("universe_csv_path") or "data/offline/stock_universe.csv")
        min_market_cap = float(profile_config.get("min_market_cap", 20_000_000_000)) if prefilter_market_cap else -1.0
        return (
            resolved_profile_name,
            load_selection_universe(universe_csv_path, min_market_cap=min_market_cap),
            universe_csv_path,
            None,
        )

    if selector_type == "csv":
        csv_path = str(profile_config.get("csv_path") or "").strip()
        if not csv_path:
            raise ValueError(f"selector profile {resolved_profile_name!r} type 'csv' requires csv_path")
        selector = build_selector_from_settings(
            selector_settings,
            profile_name=resolved_profile_name,
            csv_path=csv_path,
        )
        return resolved_profile_name, selector.select(as_of), None, csv_path

    raise ValueError(f"selector profile {resolved_profile_name!r} is not supported by selector_strategy_backtest")


def _pct(value: int | float | None) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:.2f}%"


if __name__ == "__main__":
    main()
