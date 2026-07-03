from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path

from models import Bar, Position, StockCandidate
from offline_data import OfflineDataStore
from position_sizing import AtrPositionSizer
from turtle_rules import evaluate_turtle_signal

from backtest.types import (
    BacktestConfig,
    BacktestPosition,
    BacktestResult,
    EquityPoint,
    ExecutedTrade,
    PendingOrder,
    PeriodReturn,
)


def load_candidates(path: str | Path) -> list[StockCandidate]:
    rows: dict[str, StockCandidate] = {}
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            symbol = (row.get("symbol") or "").strip()
            if not symbol:
                continue
            name = (row.get("name") or "").strip()
            reason = (row.get("reason") or "").strip()
            existing = rows.get(symbol)
            if existing is None:
                rows[symbol] = StockCandidate(symbol=symbol, name=name, reason=reason)
                continue
            if not existing.name and name:
                rows[symbol] = StockCandidate(symbol=symbol, name=name, reason=existing.reason or reason)
    return list(rows.values())


def load_bars_for_candidates(
    candidates: list[StockCandidate],
    store: OfflineDataStore,
    start_date: date | None,
    end_date: date | None,
    *,
    minimum_history: int,
) -> tuple[dict[str, list[Bar]], list[str], list[str]]:
    bars_by_symbol: dict[str, list[Bar]] = {}
    missing_symbols: list[str] = []
    too_short_symbols: list[str] = []
    for candidate in candidates:
        bars = store.load_bars(candidate.symbol, end_date=end_date)
        if start_date is not None:
            bars = [bar for bar in bars if bar.trade_date >= start_date]
        if not bars:
            missing_symbols.append(candidate.symbol)
            continue
        if len(bars) <= minimum_history:
            too_short_symbols.append(candidate.symbol)
            continue
        bars_by_symbol[candidate.symbol] = bars
    return bars_by_symbol, missing_symbols, too_short_symbols


def run_backtest(
    *,
    candidates: list[StockCandidate],
    bars_by_symbol: dict[str, list[Bar]],
    config: BacktestConfig,
) -> BacktestResult:
    bar_maps = {symbol: {bar.trade_date: bar for bar in bars} for symbol, bars in bars_by_symbol.items()}
    bars_by_date: dict[date, list[tuple[StockCandidate, int, Bar]]] = defaultdict(list)
    for candidate in candidates:
        bars = bars_by_symbol.get(candidate.symbol, [])
        for index, bar in enumerate(bars):
            bars_by_date[bar.trade_date].append((candidate, index, bar))
    trading_dates = sorted(bars_by_date)

    cash = config.initial_cash
    positions: dict[str, BacktestPosition] = {}
    pending_orders: dict[str, PendingOrder] = {}
    closed_trades: list[ExecutedTrade] = []
    latest_closes: dict[str, float] = {}
    equity_curve: list[EquityPoint] = []
    dropped_orders: list[str] = []

    for current_date in trading_dates:
        todays_bars = bars_by_date[current_date]
        for order in _orders_for_execution(pending_orders, current_date, bar_maps, action="SELL"):
            bar = bar_maps[order.symbol][current_date]
            position = positions.pop(order.symbol, None)
            pending_orders.pop(order.symbol, None)
            if position is None:
                continue
            fill_price = _apply_slippage(bar.open, order.action, config.slippage_bps)
            exit_value = position.shares * fill_price
            exit_commission = exit_value * config.commission_rate
            cash += exit_value - exit_commission
            gross_pnl = exit_value - position.entry_value
            net_pnl = exit_value - exit_commission - position.entry_value - position.entry_commission
            basis = position.entry_value + position.entry_commission
            closed_trades.append(
                ExecutedTrade(
                    symbol=position.symbol,
                    name=position.name,
                    status="CLOSED",
                    entry_signal_date=position.entry_signal_date,
                    entry_date=position.entry_date,
                    entry_price=position.entry_price,
                    shares=position.shares,
                    entry_reason=position.entry_reason,
                    exit_signal_date=order.signal_date,
                    exit_date=current_date,
                    exit_price=fill_price,
                    exit_reason=order.reason,
                    gross_pnl=gross_pnl,
                    net_pnl=net_pnl,
                    return_pct=(net_pnl / basis) if basis else None,
                    holding_days=(current_date - position.entry_date).days,
                    total_commission=position.entry_commission + exit_commission,
                )
            )

        for order in _orders_for_execution(pending_orders, current_date, bar_maps, action="BUY"):
            bar = bar_maps[order.symbol][current_date]
            pending_orders.pop(order.symbol, None)
            if order.symbol in positions:
                continue
            fill_price = _apply_slippage(bar.open, order.action, config.slippage_bps)
            size = AtrPositionSizer(
                account_equity=order.equity_snapshot,
                risk_per_trade=config.risk_per_trade,
                lot_size=config.lot_size,
                stop_atr_multiple=config.stop_atr_multiple,
            ).size(price=fill_price, atr=order.atr or 0.0)
            if size.shares <= 0:
                continue
            affordable_shares = _affordable_shares(
                cash=cash,
                price=fill_price,
                commission_rate=config.commission_rate,
                lot_size=config.lot_size,
            )
            shares = min(size.shares, affordable_shares)
            if shares <= 0:
                continue
            entry_value = shares * fill_price
            entry_commission = entry_value * config.commission_rate
            cash -= entry_value + entry_commission
            positions[order.symbol] = BacktestPosition(
                symbol=order.symbol,
                name=order.name,
                shares=shares,
                entry_signal_date=order.signal_date,
                entry_date=current_date,
                entry_price=fill_price,
                entry_value=entry_value,
                entry_commission=entry_commission,
                entry_reason=order.reason,
                stop_loss=max(0.0, fill_price - config.stop_atr_multiple * (order.atr or 0.0)),
                atr=order.atr,
                risk_amount=order.risk_amount,
            )

        for _, _, bar in todays_bars:
            latest_closes[bar.symbol] = bar.close

        total_equity = cash + _market_value(positions, latest_closes)
        for candidate, index, bar in sorted(todays_bars, key=lambda item: item[0].symbol):
            symbol_bars = bars_by_symbol[candidate.symbol]
            completed_bars = symbol_bars[:index]
            current_position = positions.get(candidate.symbol)
            simulated_position = (
                Position(
                    symbol=current_position.symbol,
                    shares=current_position.shares,
                    avg_cost=current_position.entry_price,
                    buy_date=current_position.entry_date,
                    strategy_status="LONG",
                    strategy_entry_date=current_position.entry_date,
                    strategy_entry_price=current_position.entry_price,
                    strategy_stop_loss=current_position.stop_loss,
                )
                if current_position is not None
                else Position(symbol=candidate.symbol)
            )
            decision = evaluate_turtle_signal(
                completed_bars=completed_bars,
                quote_price=bar.close,
                position=simulated_position,
                entry_window=config.entry_window,
                exit_window=config.exit_window,
                atr_window=config.atr_window,
                position_sizer=AtrPositionSizer(
                    account_equity=total_equity,
                    risk_per_trade=config.risk_per_trade,
                    lot_size=config.lot_size,
                    stop_atr_multiple=config.stop_atr_multiple,
                ),
            )
            if decision is None:
                continue
            pending_orders[candidate.symbol] = PendingOrder(
                symbol=candidate.symbol,
                name=candidate.name,
                action=decision.action,
                signal_date=current_date,
                signal_price=bar.close,
                reason=decision.reason,
                risk_note=decision.risk_note,
                equity_snapshot=total_equity,
                atr=decision.size.atr if decision.size is not None else current_position.atr if current_position else None,
                stop_loss=decision.size.stop_loss if decision.size is not None else current_position.stop_loss if current_position else None,
                risk_amount=decision.size.risk_amount if decision.size is not None else current_position.risk_amount if current_position else None,
            )

        equity_curve.append(EquityPoint(current_date, cash, _market_value(positions, latest_closes), total_equity))

    for symbol, order in sorted(pending_orders.items()):
        dropped_orders.append(f"{order.signal_date.isoformat()}:{symbol}:{order.action}")

    equity_curve = _with_drawdowns(equity_curve)
    open_positions = [
        ExecutedTrade(
            symbol=position.symbol,
            name=position.name,
            status="OPEN",
            entry_signal_date=position.entry_signal_date,
            entry_date=position.entry_date,
            entry_price=position.entry_price,
            shares=position.shares,
            entry_reason=position.entry_reason,
            total_commission=position.entry_commission,
            latest_date=trading_dates[-1] if trading_dates else position.entry_date,
            latest_price=latest_closes.get(position.symbol, position.entry_price),
            return_pct=_open_return_pct(position, latest_closes.get(position.symbol, position.entry_price)),
            holding_days=((trading_dates[-1] - position.entry_date).days if trading_dates else 0),
        )
        for position in sorted(positions.values(), key=lambda item: item.symbol)
    ]
    trades = closed_trades + open_positions
    summary = build_summary(
        config=config,
        candidates=candidates,
        closed_trades=closed_trades,
        open_positions=open_positions,
        equity_curve=equity_curve,
    )
    return BacktestResult(
        config=config,
        symbols=candidates,
        trades=trades,
        equity_curve=equity_curve,
        monthly_returns=build_period_returns(equity_curve, "month", config.initial_cash),
        yearly_returns=build_period_returns(equity_curve, "year", config.initial_cash),
        summary=summary,
        dropped_orders=dropped_orders,
    )


def build_summary(
    *,
    config: BacktestConfig,
    candidates: list[StockCandidate],
    closed_trades: list[ExecutedTrade],
    open_positions: list[ExecutedTrade],
    equity_curve: list[EquityPoint],
) -> dict[str, int | float | None]:
    ending_equity = equity_curve[-1].total_equity if equity_curve else config.initial_cash
    total_return = ending_equity / config.initial_cash - 1 if config.initial_cash else 0.0
    if len(equity_curve) >= 2:
        elapsed_days = max((equity_curve[-1].trade_date - equity_curve[0].trade_date).days, 1)
        annualized_return = (ending_equity / config.initial_cash) ** (365 / elapsed_days) - 1
    else:
        annualized_return = total_return
    wins = [trade for trade in closed_trades if (trade.net_pnl or 0.0) > 0]
    losses = [trade for trade in closed_trades if (trade.net_pnl or 0.0) < 0]
    gross_profit = sum(trade.net_pnl or 0.0 for trade in wins)
    gross_loss = abs(sum(trade.net_pnl or 0.0 for trade in losses))
    avg_holding_days = (
        sum(trade.holding_days or 0 for trade in closed_trades) / len(closed_trades)
        if closed_trades
        else None
    )
    return {
        "symbols_count": len(candidates),
        "trade_count": len(closed_trades),
        "open_positions_count": len(open_positions),
        "total_return": total_return,
        "annualized_return": annualized_return,
        "max_drawdown": max((point.drawdown for point in equity_curve), default=0.0),
        "win_rate": (len(wins) / len(closed_trades)) if closed_trades else None,
        "profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else None,
        "avg_holding_days": avg_holding_days,
        "ending_equity": ending_equity,
    }


def build_period_returns(
    equity_curve: list[EquityPoint],
    period: str,
    initial_cash: float,
) -> list[PeriodReturn]:
    if period not in {"month", "year"}:
        raise ValueError("period must be month or year")
    period_ends: dict[str, EquityPoint] = {}
    for point in equity_curve:
        key = point.trade_date.strftime("%Y-%m") if period == "month" else point.trade_date.strftime("%Y")
        period_ends[key] = point
    returns: list[PeriodReturn] = []
    previous_equity = initial_cash
    for key in sorted(period_ends):
        point = period_ends[key]
        returns.append(
            PeriodReturn(
                period=key,
                start_equity=previous_equity,
                end_equity=point.total_equity,
                return_pct=(point.total_equity / previous_equity - 1) if previous_equity else 0.0,
            )
        )
        previous_equity = point.total_equity
    return returns


def _orders_for_execution(
    pending_orders: dict[str, PendingOrder],
    current_date: date,
    bar_maps: dict[str, dict[date, Bar]],
    *,
    action: str,
) -> list[PendingOrder]:
    return sorted(
        [
            order
            for order in pending_orders.values()
            if order.action == action and current_date > order.signal_date and current_date in bar_maps[order.symbol]
        ],
        key=lambda item: (item.signal_date, item.symbol),
    )


def _affordable_shares(cash: float, price: float, commission_rate: float, lot_size: int) -> int:
    if cash <= 0 or price <= 0:
        return 0
    cash_per_share = price * (1 + commission_rate)
    raw = int(cash / cash_per_share)
    return (raw // lot_size) * lot_size


def _apply_slippage(price: float, action: str, slippage_bps: float) -> float:
    slippage_ratio = slippage_bps / 10_000
    if action == "BUY":
        return price * (1 + slippage_ratio)
    return price * (1 - slippage_ratio)


def _market_value(positions: dict[str, BacktestPosition], latest_closes: dict[str, float]) -> float:
    total = 0.0
    for position in positions.values():
        total += position.shares * latest_closes.get(position.symbol, position.entry_price)
    return total


def _with_drawdowns(points: list[EquityPoint]) -> list[EquityPoint]:
    peak = 0.0
    output: list[EquityPoint] = []
    for point in points:
        peak = max(peak, point.total_equity)
        drawdown = 0.0 if peak <= 0 else 1 - point.total_equity / peak
        output.append(replace(point, drawdown=drawdown))
    return output


def _open_return_pct(position: BacktestPosition, latest_price: float) -> float:
    basis = position.entry_value + position.entry_commission
    current_value = latest_price * position.shares
    return (current_value - basis) / basis if basis else 0.0
