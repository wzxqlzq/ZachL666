import argparse
from datetime import datetime

from backtest.engine import load_bars_for_candidates, load_candidates, run_backtest
from backtest.reporting import pct, write_legacy_trades_csv
from backtest.types import BacktestConfig
from offline_data import OfflineDataStore
from turtle_rules import required_turtle_history


def parse_date(raw: str):
    return datetime.strptime(raw, "%Y-%m-%d").date() if raw else None


def summarize(result) -> list[str]:
    closed_returns = [trade.return_pct for trade in result.trades if trade.status == "CLOSED" and trade.return_pct is not None]
    wins = [value for value in closed_returns if value > 0]
    open_returns = [trade.return_pct for trade in result.trades if trade.status == "OPEN" and trade.return_pct is not None]

    lines = [
        f"closed_trades={result.summary['trade_count']}",
        f"open_positions={result.summary['open_positions_count']}",
    ]
    if closed_returns:
        lines.extend(
            [
                f"win_rate={len(wins) / len(closed_returns):.2%}",
                f"avg_closed_return={pct(sum(closed_returns) / len(closed_returns))}",
                f"best_closed_return={pct(max(closed_returns))}",
                f"worst_closed_return={pct(min(closed_returns))}",
            ]
        )
    if open_returns:
        lines.append(f"avg_open_return={pct(sum(open_returns) / len(open_returns))}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidates", default="data/candidates.csv")
    parser.add_argument("--data-root", default="data/offline/daily_bars")
    parser.add_argument("--output", default="selection_results/backtest_turtle.csv")
    parser.add_argument("--start-date", default="")
    parser.add_argument("--end-date", default="")
    parser.add_argument("--entry-window", type=int, default=55)
    parser.add_argument("--exit-window", type=int, default=20)
    parser.add_argument("--atr-window", type=int, default=20)
    parser.add_argument("--account-equity", type=float, default=1_000_000)
    parser.add_argument("--risk-per-trade", type=float, default=0.01)
    parser.add_argument("--lot-size", type=int, default=100)
    parser.add_argument("--stop-atr-multiple", type=float, default=2.0)
    args = parser.parse_args()

    candidates = load_candidates(args.candidates)
    store = OfflineDataStore(root=str(_offline_root(args.data_root)))
    config = BacktestConfig(
        initial_cash=args.account_equity,
        entry_window=args.entry_window,
        exit_window=args.exit_window,
        atr_window=args.atr_window,
        risk_per_trade=args.risk_per_trade,
        lot_size=args.lot_size,
        stop_atr_multiple=args.stop_atr_multiple,
    )
    bars_by_symbol, missing_symbols, too_short_symbols = load_bars_for_candidates(
        candidates,
        store,
        parse_date(args.start_date),
        parse_date(args.end_date),
        minimum_history=required_turtle_history(config.entry_window, config.exit_window, config.atr_window),
    )
    eligible = [candidate for candidate in candidates if candidate.symbol in bars_by_symbol]
    result = run_backtest(candidates=eligible, bars_by_symbol=bars_by_symbol, config=config)
    result.missing_symbols = missing_symbols
    result.too_short_symbols = too_short_symbols
    write_legacy_trades_csv(args.output, result)

    print(f"candidates={len(candidates)}")
    print(f"missing_bars={len(missing_symbols)}")
    print(f"too_short={len(too_short_symbols)}")
    for line in summarize(result):
        print(line)
    print(f"output={args.output}")


def _offline_root(data_root: str):
    path = str(data_root).rstrip("/\\")
    if path.endswith("daily_bars"):
        return data_root[: -len("daily_bars")].rstrip("/\\") or "."
    return data_root


if __name__ == "__main__":
    main()
