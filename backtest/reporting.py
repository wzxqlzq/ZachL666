from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

from backtest.types import BacktestResult, ExecutedTrade


def write_backtest_output(result: BacktestResult, output_dir: str | Path) -> Path:
    target = _next_output_dir(Path(output_dir))
    target.mkdir(parents=True, exist_ok=False)
    _write_summary_json(target / "summary.json", result)
    _write_trades_csv(target / "trades.csv", result.trades)
    _write_equity_curve_csv(target / "equity_curve.csv", result)
    _write_period_returns_csv(target / "monthly_returns.csv", result.monthly_returns)
    _write_period_returns_csv(target / "yearly_returns.csv", result.yearly_returns)
    return target


def write_legacy_trades_csv(path: str | Path, result: BacktestResult) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "symbol",
                "name",
                "status",
                "entry_date",
                "entry_price",
                "exit_date",
                "exit_price",
                "return_pct",
                "holding_days",
            ],
        )
        writer.writeheader()
        for trade in result.trades:
            writer.writerow(
                {
                    "symbol": trade.symbol,
                    "name": trade.name,
                    "status": trade.status,
                    "entry_date": trade.entry_date.isoformat(),
                    "entry_price": f"{trade.entry_price:.4f}",
                    "exit_date": trade.exit_date.isoformat() if trade.exit_date else "",
                    "exit_price": (
                        f"{trade.exit_price:.4f}"
                        if trade.exit_price is not None
                        else f"{(trade.latest_price or 0.0):.4f}"
                    ),
                    "return_pct": pct(trade.return_pct or 0.0),
                    "holding_days": trade.holding_days or 0,
                }
            )


def pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _write_summary_json(path: Path, result: BacktestResult) -> None:
    payload = {
        "config": {
            "initial_cash": result.config.initial_cash,
            "entry_window": result.config.entry_window,
            "exit_window": result.config.exit_window,
            "atr_window": result.config.atr_window,
            "risk_per_trade": result.config.risk_per_trade,
            "lot_size": result.config.lot_size,
            "stop_atr_multiple": result.config.stop_atr_multiple,
            "commission_rate": result.config.commission_rate,
            "slippage_bps": result.config.slippage_bps,
        },
        "summary": result.summary,
        "missing_symbols": result.missing_symbols,
        "too_short_symbols": result.too_short_symbols,
        "dropped_orders": result.dropped_orders,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_trades_csv(path: Path, trades: list[ExecutedTrade]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "symbol",
                "name",
                "status",
                "entry_signal_date",
                "entry_date",
                "entry_price",
                "shares",
                "entry_reason",
                "exit_signal_date",
                "exit_date",
                "exit_price",
                "exit_reason",
                "gross_pnl",
                "net_pnl",
                "return_pct",
                "holding_days",
                "total_commission",
                "latest_date",
                "latest_price",
            ],
        )
        writer.writeheader()
        for trade in trades:
            writer.writerow(
                {
                    "symbol": trade.symbol,
                    "name": trade.name,
                    "status": trade.status,
                    "entry_signal_date": trade.entry_signal_date.isoformat(),
                    "entry_date": trade.entry_date.isoformat(),
                    "entry_price": _float(trade.entry_price, 4),
                    "shares": trade.shares,
                    "entry_reason": trade.entry_reason,
                    "exit_signal_date": trade.exit_signal_date.isoformat() if trade.exit_signal_date else "",
                    "exit_date": trade.exit_date.isoformat() if trade.exit_date else "",
                    "exit_price": _float(trade.exit_price, 4),
                    "exit_reason": trade.exit_reason or "",
                    "gross_pnl": _float(trade.gross_pnl, 4),
                    "net_pnl": _float(trade.net_pnl, 4),
                    "return_pct": _float(trade.return_pct, 6),
                    "holding_days": trade.holding_days if trade.holding_days is not None else "",
                    "total_commission": _float(trade.total_commission, 4),
                    "latest_date": trade.latest_date.isoformat() if trade.latest_date else "",
                    "latest_price": _float(trade.latest_price, 4),
                }
            )


def _write_equity_curve_csv(path: Path, result: BacktestResult) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["date", "cash", "market_value", "total_equity", "drawdown"],
        )
        writer.writeheader()
        for point in result.equity_curve:
            writer.writerow(
                {
                    "date": point.trade_date.isoformat(),
                    "cash": _float(point.cash, 4),
                    "market_value": _float(point.market_value, 4),
                    "total_equity": _float(point.total_equity, 4),
                    "drawdown": _float(point.drawdown, 6),
                }
            )


def _write_period_returns_csv(path: Path, returns) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["period", "start_equity", "end_equity", "return_pct"],
        )
        writer.writeheader()
        for item in returns:
            writer.writerow(
                {
                    "period": item.period,
                    "start_equity": _float(item.start_equity, 4),
                    "end_equity": _float(item.end_equity, 4),
                    "return_pct": _float(item.return_pct, 6),
                }
            )


def _next_output_dir(base_dir: Path) -> Path:
    base_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    target = base_dir / stamp
    if not target.exists():
        return target
    suffix = 1
    while True:
        candidate = base_dir / f"{stamp}_{suffix:02d}"
        if not candidate.exists():
            return candidate
        suffix += 1


def _float(value: float | None, digits: int) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}"
