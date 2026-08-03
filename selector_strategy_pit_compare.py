from __future__ import annotations

import argparse
import csv
from bisect import bisect_right
from collections import defaultdict
from collections import OrderedDict
from datetime import date, datetime
from pathlib import Path

from backtest.reporting import write_backtest_output
from backtest.system import (
    SelectionSnapshot,
    _affordable_shares,
    _apply_slippage,
    _market_value,
    _open_return_pct,
    _with_drawdowns,
    write_selection_snapshots,
)
from backtest.engine import build_period_returns, build_summary
from backtest.types import BacktestConfig, BacktestPosition, BacktestResult, EquityPoint, ExecutedTrade, PendingOrder
from historical_market_cap import (
    AkshareHistoricalMarketCapProvider,
    CachedHistoricalMarketCapProvider,
    HistoricalMarketCapStore,
)
from models import Position, StockCandidate, StockSelectionDetails
from offline_data import OfflineDataStore
from position_sizing import AtrPositionSizer
from selector_factory import resolve_selector_profile
from selector_strategy_backtest import load_runtime_config, parse_date
from stock_selector import MovingAverageGuardRuleBasedStockSelector, RuleBasedStockSelector
from selector_strategy_compare import build_backtest_config, build_comparison_row, write_comparison_csv, write_report
from turtle_rules import evaluate_turtle_signal


RULE_SELECTOR_TYPES = {
    "rule_based": RuleBasedStockSelector,
    "rule_based_ma_guard": MovingAverageGuardRuleBasedStockSelector,
}


class PrecomputedSelector:
    def __init__(
        self,
        selections: dict[date, list[StockCandidate]],
        preselections: dict[date, list[StockCandidate]],
        excluded: dict[date, list[StockCandidate]],
    ):
        self.selections = selections
        self.preselections = preselections
        self.excluded = excluded

    def select_with_details(self, as_of: date) -> StockSelectionDetails:
        return StockSelectionDetails(
            before_trend_filter=self.preselections.get(as_of, []),
            selected=self.selections.get(as_of, []),
            excluded_by_active_trend=self.excluded.get(as_of, []),
        )


def main() -> None:
    args = parse_args()
    config = load_runtime_config(args.config)
    selector_settings = config.get("selector", {})
    profiles = resolve_profiles(args.selector_profiles, selector_settings)
    start_date = parse_date(args.start_date)
    end_date = parse_date(args.end_date)
    backtest_config = build_backtest_config(args, config.get("strategy", {}))
    output_dir = next_output_dir(Path(args.output_dir))
    store = OfflineDataStore(args.offline_root)
    market_cap_provider = CachedHistoricalMarketCapProvider(
        HistoricalMarketCapStore(args.historical_market_cap_root),
        AkshareHistoricalMarketCapProvider(period="近十年"),
    )
    universe_rows = load_universe_rows(args.universe_csv)
    calendar = trade_calendar(store, args.probe_symbol, start_date, end_date)
    selection_as_of_dates = weekly_selection_dates(calendar, store.load_bars(args.probe_symbol, end_date=end_date))

    rows: list[dict[str, object]] = []
    for profile in profiles:
        print(f"[pit_profile] {profile} precomputing selections")
        profile_name, definition = resolve_selector_profile(selector_settings, profile_name=profile)
        selector_type = str(definition.get("type") or "").strip()
        selector = build_rule_selector(profile_name, definition, market_cap_provider)
        selections, preselections, excluded = precompute_selections(
            selector=selector,
            selector_type=selector_type,
            universe_rows=universe_rows,
            store=store,
            selection_as_of_dates=selection_as_of_dates,
            end_date=end_date,
            progress_interval=args.progress_interval,
        )
        ever_selected = sorted({candidate.symbol for items in selections.values() for candidate in items})
        print(f"[pit_profile] {profile} ever_selected={len(ever_selected)}")
        candidates = [
            StockCandidate(symbol=row["symbol"], name=row.get("name", ""), reason=f"{selector_type}_pit_universe")
            for row in universe_rows
            if row["symbol"] in set(ever_selected)
        ]
        result, snapshots = run_lazy_backtest(
            universe_candidates=candidates,
            selector=PrecomputedSelector(selections, preselections, excluded),
            store=store,
            config=backtest_config,
            start_date=start_date,
            end_date=end_date,
            probe_symbol=args.probe_symbol,
        )
        profile_dir = write_backtest_output(result, output_dir / profile_name)
        write_selection_snapshots(profile_dir / "weekly_selections.csv", snapshots)
        rows.append(
            build_comparison_row(
                profile_name=profile_name,
                selector_type=selector_type,
                result=result,
                output_dir=profile_dir,
            )
        )
        print(
            f"[pit_profile] {profile} done total_return={result.summary['total_return']:.4f} "
            f"max_drawdown={result.summary['max_drawdown']:.4f} trades={result.summary['trade_count']}"
        )

    comparison_path = output_dir / "comparison.csv"
    write_comparison_csv(comparison_path, rows)
    report_path = output_dir / "report.md"
    write_report(
        report_path,
        rows,
        start_date=args.start_date,
        end_date=args.end_date,
        selector_profiles=profiles,
        market_cap_mode="historical",
    )
    write_metadata(output_dir / "metadata.txt", args, universe_rows, selection_as_of_dates)
    print(f"comparison_csv={comparison_path}")
    print(f"report={report_path}")
    print(f"output_dir={output_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--offline-root", default="data/offline_10y")
    parser.add_argument("--historical-market-cap-root", default="data/offline/historical_market_caps")
    parser.add_argument("--selector-profiles", nargs="+", required=True)
    parser.add_argument("--universe-csv", required=True)
    parser.add_argument("--probe-symbol", default="000001.SZ")
    parser.add_argument("--output-dir", default="backtests/selector_strategy_pit_compare")
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--progress-interval", type=int, default=100)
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


def resolve_profiles(raw_profiles: list[str], selector_settings: dict[str, object]) -> list[str]:
    profiles = []
    for item in raw_profiles:
        profiles.extend(part.strip() for part in item.split(",") if part.strip())
    for profile in profiles:
        _, definition = resolve_selector_profile(selector_settings, profile_name=profile)
        selector_type = str(definition.get("type") or "").strip()
        if selector_type not in RULE_SELECTOR_TYPES:
            raise ValueError(f"profile {profile!r} type {selector_type!r} is not supported by PIT compare")
    return profiles


def build_rule_selector(profile_name: str, definition: dict[str, object], market_cap_provider):
    selector_type = str(definition.get("type") or "").strip()
    raw_config = definition.get("config", {})
    if not isinstance(raw_config, dict):
        raise ValueError(f"selector profile {profile_name!r} config must be an object")
    config = raw_config
    return RULE_SELECTOR_TYPES[selector_type](
        universe_csv_path="unused.csv",
        market_data=None,
        min_avg_amount_20=float(config.get("min_avg_amount_20", 500_000_000)),
        min_atr_ratio=float(config.get("min_atr_ratio", 0.03)),
        max_atr_ratio=float(config.get("max_atr_ratio", 0.07)),
        min_market_cap=float(config.get("min_market_cap", 20_000_000_000)),
        market_cap_provider=market_cap_provider,
    )


def precompute_selections(
    *,
    selector,
    selector_type: str,
    universe_rows: list[dict[str, str]],
    store: OfflineDataStore,
    selection_as_of_dates: list[date],
    end_date: date,
    progress_interval: int,
) -> tuple[dict[date, list[StockCandidate]], dict[date, list[StockCandidate]], dict[date, list[StockCandidate]]]:
    selections: dict[date, list[StockCandidate]] = defaultdict(list)
    preselections: dict[date, list[StockCandidate]] = defaultdict(list)
    excluded: dict[date, list[StockCandidate]] = defaultdict(list)
    for index, row in enumerate(universe_rows, start=1):
        symbol = row["symbol"]
        bars = store.load_bars(symbol, end_date=end_date)
        if not bars:
            continue
        dates = [bar.trade_date for bar in bars]
        for as_of in selection_as_of_dates:
            if selector._market_cap(row, as_of) <= selector.min_market_cap:
                continue
            bar_index = bisect_right(dates, as_of)
            if bar_index <= 0:
                continue
            visible_bars = bars[:bar_index]
            if not selector._passes_simple_price_and_volume_rules(visible_bars):
                continue
            candidate = StockCandidate(symbol=symbol, name=row.get("name", ""), reason=selector.candidate_reason)
            preselections[as_of].append(candidate)
            if selector._is_waiting_for_next_breakout(visible_bars):
                selections[as_of].append(candidate)
            else:
                excluded[as_of].append(
                    StockCandidate(symbol=symbol, name=row.get("name", ""), reason="active_turtle_trend")
                )
        if index % progress_interval == 0 or index == len(universe_rows):
            selected_count = len({candidate.symbol for items in selections.values() for candidate in items})
            print(
                f"[pit_precompute] type={selector_type} {index}/{len(universe_rows)} "
                f"ever_selected={selected_count}",
                flush=True,
            )
    return dict(selections), dict(preselections), dict(excluded)


class LazyBarStore:
    def __init__(self, store: OfflineDataStore, end_date: date, max_symbols: int = 160):
        self.store = store
        self.end_date = end_date
        self.max_symbols = max_symbols
        self.cache: OrderedDict[str, tuple[list, list[date]]] = OrderedDict()

    def bars(self, symbol: str):
        if symbol in self.cache:
            value = self.cache.pop(symbol)
            self.cache[symbol] = value
            return value
        bars = self.store.load_bars(symbol, end_date=self.end_date)
        dates = [bar.trade_date for bar in bars]
        value = (bars, dates)
        self.cache[symbol] = value
        while len(self.cache) > self.max_symbols:
            self.cache.popitem(last=False)
        return value

    def bar_on(self, symbol: str, trade_date: date):
        bars, dates = self.bars(symbol)
        index = bisect_right(dates, trade_date) - 1
        if index < 0 or dates[index] != trade_date:
            return None
        return bars[index]

    def completed_bars(self, symbol: str, trade_date: date):
        bars, dates = self.bars(symbol)
        index = bisect_right(dates, trade_date) - 1
        if index < 0 or dates[index] != trade_date:
            return None, []
        return bars[index], bars[:index]


def run_lazy_backtest(
    *,
    universe_candidates: list[StockCandidate],
    selector: PrecomputedSelector,
    store: OfflineDataStore,
    config: BacktestConfig,
    start_date: date,
    end_date: date,
    probe_symbol: str,
) -> tuple[BacktestResult, list[SelectionSnapshot]]:
    probe_bars = store.load_bars(probe_symbol, end_date=end_date)
    full_calendar = [bar.trade_date for bar in probe_bars if bar.trade_date <= end_date]
    trade_calendar = [trade_date for trade_date in full_calendar if start_date <= trade_date <= end_date]
    if not trade_calendar:
        raise RuntimeError(f"No trade dates found for {probe_symbol} in {start_date.isoformat()}..{end_date.isoformat()}")

    lazy_bars = LazyBarStore(store, end_date=end_date)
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
            selection_as_of = previous_trade_date(full_calendar, current_date) or current_date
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

        for symbol, order in list(sorted(pending_orders.items())):
            if order.action != "SELL":
                continue
            bar = lazy_bars.bar_on(symbol, current_date)
            if bar is None:
                continue
            position = positions.pop(symbol, None)
            pending_orders.pop(symbol, None)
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

        for symbol, order in list(sorted(pending_orders.items())):
            if order.action != "BUY":
                continue
            bar = lazy_bars.bar_on(symbol, current_date)
            if bar is None:
                continue
            pending_orders.pop(symbol, None)
            if symbol in positions:
                continue
            fill_price = _apply_slippage(bar.open, order.action, config.slippage_bps)
            size = AtrPositionSizer(
                account_equity=order.equity_snapshot,
                risk_per_trade=config.risk_per_trade,
                lot_size=config.lot_size,
                stop_atr_multiple=config.stop_atr_multiple,
            ).size(price=fill_price, atr=order.atr or 0.0)
            affordable_shares = _affordable_shares(cash, fill_price, config.commission_rate, config.lot_size)
            shares = min(size.shares, affordable_shares)
            if shares <= 0:
                continue
            entry_value = shares * fill_price
            entry_commission = entry_value * config.commission_rate
            cash -= entry_value + entry_commission
            positions[symbol] = BacktestPosition(
                symbol=symbol,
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

        tracked_symbols = sorted(set(current_candidates) | set(positions))
        for symbol in tracked_symbols:
            current_bar = lazy_bars.bar_on(symbol, current_date)
            if current_bar is not None:
                latest_closes[symbol] = current_bar.close

        total_equity = cash + _market_value(positions, latest_closes)
        for symbol in tracked_symbols:
            current_bar, completed_bars = lazy_bars.completed_bars(symbol, current_date)
            if current_bar is None:
                continue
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
            candidate = current_candidates.get(symbol) or StockCandidate(
                symbol=symbol,
                name=(current_position.name if current_position else ""),
            )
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
    summary = build_summary(
        config=config,
        candidates=universe_candidates,
        closed_trades=closed_trades,
        open_positions=open_positions,
        equity_curve=equity_curve,
    )
    summary.update(
        {
            "weekly_selection_runs": len(snapshots),
            "avg_weekly_preselection_count": (
                sum(snapshot.before_trend_filter_count for snapshot in snapshots) / len(snapshots)
                if snapshots
                else 0.0
            ),
            "avg_weekly_selected_count": (
                sum(snapshot.selected_count for snapshot in snapshots) / len(snapshots) if snapshots else 0.0
            ),
            "max_weekly_selected_count": max((snapshot.selected_count for snapshot in snapshots), default=0),
            "ever_selected_count": len({symbol for snapshot in snapshots for symbol in snapshot.selected_symbols}),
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
    return result, snapshots


def previous_trade_date(trade_dates: list[date], current_date: date) -> date | None:
    index = bisect_right(trade_dates, current_date) - 1
    if index <= 0:
        return None
    return trade_dates[index - 1]


def trade_calendar(store: OfflineDataStore, probe_symbol: str, start_date: date, end_date: date) -> list[date]:
    bars = store.load_bars(probe_symbol, end_date=end_date)
    return [bar.trade_date for bar in bars if start_date <= bar.trade_date <= end_date]


def weekly_selection_dates(trade_dates: list[date], full_probe_bars) -> list[date]:
    full_calendar = [bar.trade_date for bar in full_probe_bars]
    output: list[date] = []
    last_week_key: tuple[int, int] | None = None
    for current_date in trade_dates:
        week_key = (current_date.isocalendar().year, current_date.isocalendar().week)
        if week_key == last_week_key:
            continue
        index = bisect_right(full_calendar, current_date) - 1
        previous = full_calendar[index - 1] if index > 0 else current_date
        output.append(previous)
        last_week_key = week_key
    return output


def load_universe_rows(path: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            symbol = (row.get("symbol") or "").strip()
            if not symbol:
                continue
            rows.append({key: (value or "").strip() for key, value in row.items()})
    return rows


def next_output_dir(base_dir: Path) -> Path:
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


def write_metadata(path: Path, args: argparse.Namespace, universe_rows: list[dict[str, str]], selection_dates: list[date]) -> None:
    path.write_text(
        "\n".join(
            [
                f"start_date={args.start_date}",
                f"end_date={args.end_date}",
                f"offline_root={args.offline_root}",
                f"universe_csv={args.universe_csv}",
                f"universe_rows={len(universe_rows)}",
                f"weekly_selection_runs={len(selection_dates)}",
                "market_cap_mode=historical",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
