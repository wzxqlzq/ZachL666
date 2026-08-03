from __future__ import annotations

import csv
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from interfaces import StockSelector
from market_cap import market_cap_value
from models import Bar, Position, StockCandidate
from position_sizing import AtrPositionSizer
from selector_factory import build_selector_from_settings
from turtle_rules import evaluate_turtle_signal

from backtest.engine import build_period_returns, build_summary
from backtest.types import (
    BacktestConfig,
    BacktestPosition,
    BacktestResult,
    EquityPoint,
    ExecutedTrade,
    PendingOrder,
)


MIN_MARKET_CAP = 20_000_000_000


@dataclass(frozen=True)
class SelectionSnapshot:
    effective_date: date
    selection_as_of: date
    before_trend_filter_count: int
    selected_count: int
    selected_symbols: tuple[str, ...]


@dataclass(frozen=True)
class IntegratedBacktestRun:
    result: BacktestResult
    selection_snapshots: list[SelectionSnapshot]


class HistoricalBarMarketData:
    def __init__(self, bars_by_symbol: dict[str, list[Bar]]):
        self.bars_by_symbol = bars_by_symbol
        self._dates = {
            symbol: [bar.trade_date for bar in bars]
            for symbol, bars in bars_by_symbol.items()
        }

    def load_daily_bars(self, symbol: str, end_date: date | None = None) -> list[Bar]:
        bars = self.bars_by_symbol.get(symbol, [])
        if end_date is None or not bars:
            return bars
        index = bisect_right(self._dates[symbol], end_date)
        return bars[:index]


def load_selection_universe(
    universe_csv_path: str | Path,
    *,
    min_market_cap: float = MIN_MARKET_CAP,
) -> list[StockCandidate]:
    rows = _load_universe_rows(universe_csv_path)
    candidates: list[StockCandidate] = []
    for row in rows:
        symbol = row.get("symbol", "")
        if not symbol or _is_excluded(row) or _is_beijing(row):
            continue
        if _market_cap(row) <= min_market_cap:
            continue
        candidates.append(
            StockCandidate(
                symbol=symbol,
                name=row.get("name", ""),
                reason="rule_based_turtle_universe",
            )
        )
    return candidates


def load_bars_for_symbols_with_history(
    symbols: list[str],
    root: str | Path,
    end_date: date,
) -> tuple[dict[str, list[Bar]], list[str]]:
    from offline_data import OfflineDataStore

    store = OfflineDataStore(str(root))
    bars_by_symbol: dict[str, list[Bar]] = {}
    missing_symbols: list[str] = []
    for symbol in symbols:
        bars = store.load_bars(symbol, end_date=end_date)
        if not bars:
            missing_symbols.append(symbol)
            continue
        bars_by_symbol[symbol] = bars
    return bars_by_symbol, missing_symbols


def run_selector_strategy_backtest(
    *,
    universe_candidates: list[StockCandidate],
    bars_by_symbol: dict[str, list[Bar]],
    selector,
    config: BacktestConfig,
    start_date: date,
    end_date: date,
    probe_symbol: str = "000001.SZ",
) -> IntegratedBacktestRun:
    if probe_symbol in bars_by_symbol:
        calendar_source = bars_by_symbol[probe_symbol]
    else:
        calendar_source = next(iter(bars_by_symbol.values()))
    full_calendar = [bar.trade_date for bar in calendar_source if bar.trade_date <= end_date]
    trade_calendar = [trade_date for trade_date in full_calendar if start_date <= trade_date <= end_date]
    if not trade_calendar:
        raise RuntimeError(f"No trade dates found for {probe_symbol} in {start_date.isoformat()}..{end_date.isoformat()}")

    date_to_bar_map = {
        symbol: {bar.trade_date: bar for bar in bars}
        for symbol, bars in bars_by_symbol.items()
    }
    date_to_index_map = {
        symbol: {bar.trade_date: index for index, bar in enumerate(bars)}
        for symbol, bars in bars_by_symbol.items()
    }
    bars_by_date: dict[date, list[tuple[str, Bar]]] = {}
    for current_date in trade_calendar:
        todays = []
        for symbol, bar_map in date_to_bar_map.items():
            bar = bar_map.get(current_date)
            if bar is not None:
                todays.append((symbol, bar))
        bars_by_date[current_date] = todays

    cash = config.initial_cash
    positions: dict[str, BacktestPosition] = {}
    pending_orders: dict[str, PendingOrder] = {}
    latest_closes: dict[str, float] = {}
    closed_trades: list[ExecutedTrade] = []
    equity_curve: list[EquityPoint] = []
    dropped_orders: list[str] = []
    snapshots: list[SelectionSnapshot] = []
    current_candidates: dict[str, StockCandidate] = {}
    last_week_key: tuple[int, int] | None = None

    for current_date in trade_calendar:
        week_key = (current_date.isocalendar().year, current_date.isocalendar().week)
        if week_key != last_week_key:
            selection_as_of = _previous_trade_date(full_calendar, current_date) or current_date
            details = selector.select_with_details(selection_as_of)
            current_candidates = {candidate.symbol: candidate for candidate in details.selected}
            snapshots.append(
                SelectionSnapshot(
                    effective_date=current_date,
                    selection_as_of=selection_as_of,
                    before_trend_filter_count=len(details.before_trend_filter),
                    selected_count=len(details.selected),
                    selected_symbols=tuple(candidate.symbol for candidate in details.selected),
                )
            )
            last_week_key = week_key

        for order in _orders_for_execution(pending_orders, current_date, date_to_bar_map, action="SELL"):
            bar = date_to_bar_map[order.symbol][current_date]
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

        for order in _orders_for_execution(pending_orders, current_date, date_to_bar_map, action="BUY"):
            bar = date_to_bar_map[order.symbol][current_date]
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

        todays_bars = bars_by_date[current_date]
        for symbol, bar in todays_bars:
            latest_closes[symbol] = bar.close

        total_equity = cash + _market_value(positions, latest_closes)
        tracked_symbols = sorted(set(current_candidates) | set(positions))
        for symbol in tracked_symbols:
            current_bar = date_to_bar_map.get(symbol, {}).get(current_date)
            if current_bar is None:
                continue
            index = date_to_index_map[symbol][current_date]
            completed_bars = bars_by_symbol[symbol][:index]
            current_position = positions.get(symbol)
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
                else Position(symbol=symbol)
            )
            decision = evaluate_turtle_signal(
                completed_bars=completed_bars,
                quote_price=current_bar.close,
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
            candidate = current_candidates.get(symbol) or StockCandidate(symbol=symbol, name=(current_position.name if current_position else ""))
            pending_orders[symbol] = PendingOrder(
                symbol=symbol,
                name=candidate.name,
                action=decision.action,
                signal_date=current_date,
                signal_price=current_bar.close,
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
            latest_date=trade_calendar[-1],
            latest_price=latest_closes.get(position.symbol, position.entry_price),
            return_pct=_open_return_pct(position, latest_closes.get(position.symbol, position.entry_price)),
            holding_days=(trade_calendar[-1] - position.entry_date).days,
        )
        for position in sorted(positions.values(), key=lambda item: item.symbol)
    ]
    trades = closed_trades + open_positions
    ever_selected_symbols = {symbol for snapshot in snapshots for symbol in snapshot.selected_symbols}
    summary = build_summary(
        config=config,
        candidates=universe_candidates,
        closed_trades=closed_trades,
        open_positions=open_positions,
        equity_curve=equity_curve,
    )
    avg_preselection = sum(snapshot.before_trend_filter_count for snapshot in snapshots) / len(snapshots) if snapshots else 0.0
    avg_selected = sum(snapshot.selected_count for snapshot in snapshots) / len(snapshots) if snapshots else 0.0
    summary.update(
        {
            "weekly_selection_runs": len(snapshots),
            "avg_weekly_preselection_count": avg_preselection,
            "avg_weekly_selected_count": avg_selected,
            "max_weekly_selected_count": max((snapshot.selected_count for snapshot in snapshots), default=0),
            "ever_selected_count": len(ever_selected_symbols),
            "trade_calendar_days": len(trade_calendar),
        }
    )
    result = BacktestResult(
        config=config,
        symbols=universe_candidates,
        trades=trades,
        equity_curve=equity_curve,
        monthly_returns=build_period_returns(equity_curve, "month", config.initial_cash),
        yearly_returns=build_period_returns(equity_curve, "year", config.initial_cash),
        summary=summary,
        dropped_orders=dropped_orders,
    )
    return IntegratedBacktestRun(result=result, selection_snapshots=snapshots)


def write_selection_snapshots(path: str | Path, snapshots: list[SelectionSnapshot]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "effective_date",
                "selection_as_of",
                "before_trend_filter_count",
                "selected_count",
                "selected_symbols",
            ],
        )
        writer.writeheader()
        for snapshot in snapshots:
            writer.writerow(
                {
                    "effective_date": snapshot.effective_date.isoformat(),
                    "selection_as_of": snapshot.selection_as_of.isoformat(),
                    "before_trend_filter_count": snapshot.before_trend_filter_count,
                    "selected_count": snapshot.selected_count,
                    "selected_symbols": ";".join(snapshot.selected_symbols),
                }
            )


def build_selector_for_bars(
    *,
    selector_settings: dict[str, object],
    bars_by_symbol: dict[str, list[Bar]],
    profile_name: str | None = None,
    universe_csv_path: str | Path | None = None,
    csv_path: str | Path | None = None,
    market_cap_provider=None,
) -> StockSelector:
    return build_selector_from_settings(
        selector_settings,
        market_data=HistoricalBarMarketData(bars_by_symbol),
        profile_name=profile_name,
        eligible_symbols=set(bars_by_symbol),
        universe_csv_path=str(universe_csv_path) if universe_csv_path else None,
        csv_path=str(csv_path) if csv_path else None,
        market_cap_provider=market_cap_provider,
    )


def _load_universe_rows(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        return [
            {key: (value or "").strip() for key, value in row.items()}
            for row in csv.DictReader(f)
            if (row.get("symbol") or "").strip()
        ]


def _previous_trade_date(trade_dates: list[date], current_date: date) -> date | None:
    index = bisect_left(trade_dates, current_date)
    if index <= 0:
        return None
    return trade_dates[index - 1]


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
            if order.action == action and current_date > order.signal_date and current_date in bar_maps.get(order.symbol, {})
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
    return sum(position.shares * latest_closes.get(position.symbol, position.entry_price) for position in positions.values())


def _with_drawdowns(points: list[EquityPoint]) -> list[EquityPoint]:
    peak = 0.0
    output: list[EquityPoint] = []
    for point in points:
        peak = max(peak, point.total_equity)
        drawdown = 0.0 if peak <= 0 else 1 - point.total_equity / peak
        output.append(EquityPoint(point.trade_date, point.cash, point.market_value, point.total_equity, drawdown))
    return output


def _open_return_pct(position: BacktestPosition, latest_price: float) -> float:
    basis = position.entry_value + position.entry_commission
    current_value = latest_price * position.shares
    return (current_value - basis) / basis if basis else 0.0


def _is_beijing(row: dict[str, str]) -> bool:
    symbol = row.get("symbol", "")
    exchange = row.get("exchange", "").upper()
    return symbol.endswith(".BJ") or exchange in {"BJ", "BSE", "BEIJING"}


def _is_excluded(row: dict[str, str]) -> bool:
    name = row.get("name") or ""
    status = (row.get("status") or "").strip().lower()
    if "ST" in name.upper():
        return True
    return status in {"suspended", "delisted", "exclude"}


def _market_cap(row: dict[str, str]) -> float:
    return market_cap_value(row)
