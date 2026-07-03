from __future__ import annotations

import argparse
from datetime import date, datetime
from pathlib import Path

from main import apply_env_overrides, deep_merge, load_dotenv, load_json
from offline_data import OfflineDataStore
from turtle_rules import required_turtle_history

from backtest.engine import load_bars_for_candidates, load_candidates, run_backtest
from backtest.reporting import write_backtest_output
from backtest.types import BacktestConfig


def main() -> None:
    args = parse_args()
    config = load_runtime_config(args.config)
    strategy_config = config.get("strategy", {})
    service_config = config.get("service", {})
    intraday_config = service_config.get("intraday", {})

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
            args.stop_atr_multiple
            if args.stop_atr_multiple is not None
            else float(strategy_config.get("stop_atr_multiple", 2.0))
        ),
        commission_rate=args.commission_rate,
        slippage_bps=args.slippage_bps,
    )

    start_date = parse_date(args.start_date)
    end_date = parse_date(args.end_date)
    candidates = load_candidates(args.symbols_csv)
    store = OfflineDataStore(args.offline_root or intraday_config.get("offline_root", "data/offline"))
    bars_by_symbol, missing_symbols, too_short_symbols = load_bars_for_candidates(
        candidates,
        store,
        start_date,
        end_date,
        minimum_history=required_turtle_history(
            backtest_config.entry_window,
            backtest_config.exit_window,
            backtest_config.atr_window,
        ),
    )
    eligible = [candidate for candidate in candidates if candidate.symbol in bars_by_symbol]
    result = run_backtest(candidates=eligible, bars_by_symbol=bars_by_symbol, config=backtest_config)
    result.missing_symbols = missing_symbols
    result.too_short_symbols = too_short_symbols
    output_dir = write_backtest_output(result, args.output_dir)

    print(f"symbols={result.summary['symbols_count']}")
    print(f"missing_bars={len(result.missing_symbols)}")
    print(f"too_short={len(result.too_short_symbols)}")
    print(f"trades={result.summary['trade_count']}")
    print(f"open_positions={result.summary['open_positions_count']}")
    print(f"total_return={_pct(result.summary['total_return'])}")
    print(f"annualized_return={_pct(result.summary['annualized_return'])}")
    print(f"max_drawdown={_pct(result.summary['max_drawdown'])}")
    print(f"win_rate={_pct(result.summary['win_rate'])}")
    print(f"ending_equity={float(result.summary['ending_equity'] or 0.0):.2f}")
    print(f"output_dir={output_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols-csv", default="data/candidates.csv")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--offline-root", default="")
    parser.add_argument("--output-dir", default="backtests")
    parser.add_argument("--start-date", default="")
    parser.add_argument("--end-date", default="")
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


def parse_date(raw: str) -> date | None:
    return datetime.strptime(raw, "%Y-%m-%d").date() if raw else None


def load_runtime_config(config_path: str) -> dict:
    load_dotenv()
    base = load_json("config.example.json")
    config_file = Path(config_path)
    if config_file.exists():
        config = deep_merge(base, load_json(str(config_file)))
    elif config_file.name == "config.json":
        config = base
    else:
        raise FileNotFoundError(f"config file not found: {config_path}")
    apply_env_overrides(config)
    return config


def _pct(value: int | float | None) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:.2f}%"
