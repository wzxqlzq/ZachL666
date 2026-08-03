import shutil
import sys
import unittest
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TMP_ROOT = Path(__file__).resolve().parents[1] / "test_tmp_selector_strategy"
TMP_ROOT.mkdir(exist_ok=True)

from backtest.system import HistoricalBarMarketData, SelectionSnapshot, load_selection_universe, run_selector_strategy_backtest
from backtest.types import BacktestConfig
from models import Bar, StockCandidate


def case_dir(name: str) -> Path:
    path = TMP_ROOT / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def make_bar(symbol: str, trade_date: date, open_price: float, high: float, low: float, close: float) -> Bar:
    return Bar(symbol=symbol, trade_date=trade_date, open=open_price, high=high, low=low, close=close, volume=100000)


@dataclass(frozen=True)
class FakeSelectionDetails:
    before_trend_filter: list[StockCandidate]
    selected: list[StockCandidate]
    excluded_by_active_trend: list[StockCandidate]


class FakeSelector:
    def __init__(self, selection_by_date):
        self.selection_by_date = selection_by_date
        self.calls = []

    def select_with_details(self, as_of: date):
        self.calls.append(as_of)
        selected = self.selection_by_date.get(as_of, [])
        return FakeSelectionDetails(before_trend_filter=selected, selected=selected, excluded_by_active_trend=[])


class SelectorStrategyBacktestTests(unittest.TestCase):
    def test_historical_market_data_slices_bars_by_end_date(self):
        bars = {
            "000001.SZ": [
                make_bar("000001.SZ", date(2026, 1, 1), 9.5, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", date(2026, 1, 2), 9.5, 10.0, 9.0, 9.5),
            ]
        }

        sliced = HistoricalBarMarketData(bars).load_daily_bars("000001.SZ", end_date=date(2026, 1, 1))

        self.assertEqual(len(sliced), 1)
        self.assertEqual(sliced[0].trade_date, date(2026, 1, 1))

    def test_selector_strategy_backtest_refreshes_selection_weekly_and_trades_selected_symbol(self):
        universe = [StockCandidate("000001.SZ", "Alpha"), StockCandidate("000002.SZ", "Beta")]
        bars_by_symbol = {
            "000001.SZ": [
                make_bar("000001.SZ", date(2026, 1, 2), 9.5, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", date(2026, 1, 5), 9.6, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", date(2026, 1, 6), 9.7, 11.0, 9.0, 10.5),
                make_bar("000001.SZ", date(2026, 1, 7), 10.0, 10.1, 8.0, 8.5),
                make_bar("000001.SZ", date(2026, 1, 8), 8.2, 8.3, 8.0, 8.1),
                make_bar("000001.SZ", date(2026, 1, 9), 8.2, 8.3, 8.0, 8.1),
                make_bar("000001.SZ", date(2026, 1, 12), 8.2, 8.3, 8.0, 8.1),
            ],
            "000002.SZ": [
                make_bar("000002.SZ", date(2026, 1, 2), 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", date(2026, 1, 5), 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", date(2026, 1, 6), 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", date(2026, 1, 7), 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", date(2026, 1, 8), 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", date(2026, 1, 9), 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", date(2026, 1, 12), 9.5, 10.0, 9.0, 9.5),
            ],
        }
        selector = FakeSelector(
            {
                date(2026, 1, 2): [StockCandidate("000001.SZ", "Alpha", "weekly_selection")],
                date(2026, 1, 9): [],
            }
        )
        config = BacktestConfig(
            initial_cash=10_000,
            entry_window=1,
            exit_window=1,
            atr_window=1,
            risk_per_trade=0.01,
            lot_size=1,
            stop_atr_multiple=1.0,
        )

        run = run_selector_strategy_backtest(
            universe_candidates=universe,
            bars_by_symbol=bars_by_symbol,
            selector=selector,
            config=config,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 12),
            probe_symbol="000001.SZ",
        )

        self.assertEqual(selector.calls[:2], [date(2026, 1, 2), date(2026, 1, 9)])
        self.assertEqual(len(run.selection_snapshots), 2)
        self.assertEqual(run.selection_snapshots[0].selected_symbols, ("000001.SZ",))
        self.assertEqual(run.result.summary["trade_count"], 1)
        closed = [trade for trade in run.result.trades if trade.status == "CLOSED"][0]
        self.assertEqual(closed.entry_date, date(2026, 1, 7))
        self.assertEqual(closed.exit_date, date(2026, 1, 8))

    def test_load_selection_universe_treats_hyphen_market_cap_as_zero(self):
        tmp = case_dir("selector_strategy_hyphen_market_cap")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,UnknownCap,SZ,-,\n"
            "000002.SZ,ValidCap,SZ,30000000000,\n",
            encoding="utf-8",
        )

        candidates = load_selection_universe(universe)

        self.assertEqual([candidate.symbol for candidate in candidates], ["000002.SZ"])

    def test_load_selection_universe_uses_configured_market_cap_threshold(self):
        tmp = case_dir("selector_strategy_market_cap_threshold")
        universe = tmp / "universe.csv"
        universe.write_text(
            "symbol,name,exchange,market_cap,status\n"
            "000001.SZ,SmallEnough,SZ,15000000000,\n"
            "000002.SZ,LargeEnough,SZ,30000000000,\n",
            encoding="utf-8",
        )

        candidates = load_selection_universe(universe, min_market_cap=10_000_000_000)

        self.assertEqual([candidate.symbol for candidate in candidates], ["000001.SZ", "000002.SZ"])


if __name__ == "__main__":
    unittest.main()
