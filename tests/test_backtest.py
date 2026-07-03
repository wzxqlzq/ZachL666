import importlib
import json
import shutil
import sys
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TMP_ROOT = Path(__file__).resolve().parents[1] / "test_tmp_backtest"
TMP_ROOT.mkdir(exist_ok=True)

from backtest.engine import build_period_returns, load_candidates, run_backtest
from backtest.reporting import write_backtest_output, write_legacy_trades_csv
from backtest.types import BacktestConfig, BacktestResult, EquityPoint
from models import Bar, Position, Quote, StockCandidate
from position_sizing import AtrPositionSizer
from strategy import TurtleStrategyEngine
from turtle_rules import evaluate_turtle_signal


def case_dir(name: str) -> Path:
    path = TMP_ROOT / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def make_bar(symbol: str, day: int, open_price: float, high: float, low: float, close: float) -> Bar:
    return Bar(
        symbol=symbol,
        trade_date=date(2026, 1, day),
        open=open_price,
        high=high,
        low=low,
        close=close,
        volume=100000,
        amount=close * 100000,
    )


class BacktestImportTests(unittest.TestCase):
    def test_backtest_cli_module_exposes_submodules(self):
        module = importlib.import_module("backtest.engine")

        self.assertTrue(hasattr(module, "run_backtest"))


class BacktestParsingTests(unittest.TestCase):
    def test_load_candidates_supports_candidate_pool_and_weekly_selection_formats(self):
        tmp = case_dir("candidate_formats")
        candidate_pool = tmp / "candidates.csv"
        candidate_pool.write_text(
            "symbol,name,reason,status\n"
            "000001.SZ,Ping An,manual,\n"
            "000002.SZ,Vanke,weekly,\n",
            encoding="utf-8",
        )
        weekly = tmp / "weekly.csv"
        weekly.write_text(
            "symbol,name,reason\n"
            "600000.SH,Pudong,rule_based_turtle_universe\n",
            encoding="utf-8",
        )

        pool_rows = load_candidates(candidate_pool)
        weekly_rows = load_candidates(weekly)

        self.assertEqual([item.symbol for item in pool_rows], ["000001.SZ", "000002.SZ"])
        self.assertEqual(pool_rows[0].name, "Ping An")
        self.assertEqual([item.symbol for item in weekly_rows], ["600000.SH"])
        self.assertEqual(weekly_rows[0].reason, "rule_based_turtle_universe")


class BacktestSignalTests(unittest.TestCase):
    def test_shared_turtle_signal_matches_live_strategy_buy_logic(self):
        bars = [
            make_bar("000001.SZ", 1, 9.5, 10.0, 9.0, 9.5),
            make_bar("000001.SZ", 2, 9.5, 10.0, 9.0, 9.5),
            make_bar("000001.SZ", 3, 9.5, 10.0, 9.0, 9.5),
        ]
        quote = Quote("000001.SZ", datetime(2026, 1, 4, 10, 0), 10.5)
        strategy = TurtleStrategyEngine(2, 2, 1, 0.01, confirm_minutes=0, account_equity=100_000, lot_size=1)

        live_signal = strategy.on_quote(StockCandidate("000001.SZ"), bars, quote, Position("000001.SZ"))[0]
        shared_decision = evaluate_turtle_signal(
            completed_bars=bars,
            quote_price=quote.price,
            position=Position("000001.SZ"),
            entry_window=2,
            exit_window=2,
            atr_window=1,
            position_sizer=AtrPositionSizer(
                account_equity=100_000,
                risk_per_trade=0.01,
                lot_size=1,
                stop_atr_multiple=2.0,
            ),
        )

        self.assertIsNotNone(shared_decision)
        self.assertEqual(shared_decision.action, live_signal.action)
        self.assertEqual(shared_decision.reason, live_signal.reason)
        self.assertEqual(shared_decision.size.shares, live_signal.suggested_shares)


class BacktestEngineTests(unittest.TestCase):
    def test_backtest_executes_signals_on_next_day_open(self):
        candidates = [StockCandidate("000001.SZ", "Alpha")]
        bars_by_symbol = {
            "000001.SZ": [
                make_bar("000001.SZ", 1, 9.5, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", 2, 9.5, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", 3, 9.8, 11.0, 9.0, 10.6),
                make_bar("000001.SZ", 4, 10.8, 11.0, 9.0, 10.4),
                make_bar("000001.SZ", 5, 10.3, 10.5, 8.0, 8.5),
                make_bar("000001.SZ", 6, 8.2, 8.5, 8.0, 8.3),
            ]
        }
        config = BacktestConfig(
            initial_cash=10_000,
            entry_window=2,
            exit_window=2,
            atr_window=1,
            risk_per_trade=0.01,
            lot_size=1,
            stop_atr_multiple=1.0,
        )

        result = run_backtest(candidates=candidates, bars_by_symbol=bars_by_symbol, config=config)

        self.assertEqual(result.summary["trade_count"], 1)
        self.assertEqual(result.summary["open_positions_count"], 0)
        closed = [trade for trade in result.trades if trade.status == "CLOSED"][0]
        self.assertEqual(closed.entry_date, date(2026, 1, 4))
        self.assertAlmostEqual(closed.entry_price, 10.8)
        self.assertEqual(closed.exit_signal_date, date(2026, 1, 5))
        self.assertEqual(closed.exit_date, date(2026, 1, 6))
        self.assertAlmostEqual(closed.exit_price, 8.2)
        self.assertAlmostEqual(result.summary["ending_equity"], 9740.0)
        self.assertEqual(len(result.equity_curve), 6)

    def test_backtest_skips_buy_when_cash_cannot_cover_minimum_size(self):
        candidates = [StockCandidate("000001.SZ", "Tiny")]
        bars_by_symbol = {
            "000001.SZ": [
                make_bar("000001.SZ", 1, 9.5, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", 2, 9.5, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", 3, 9.8, 11.0, 9.0, 10.6),
                make_bar("000001.SZ", 4, 10.8, 11.0, 9.0, 10.4),
            ]
        }
        config = BacktestConfig(
            initial_cash=5,
            entry_window=2,
            exit_window=2,
            atr_window=1,
            risk_per_trade=1.0,
            lot_size=1,
            stop_atr_multiple=1.0,
        )

        result = run_backtest(candidates=candidates, bars_by_symbol=bars_by_symbol, config=config)

        self.assertEqual(result.summary["trade_count"], 0)
        self.assertEqual(result.summary["open_positions_count"], 0)
        self.assertAlmostEqual(result.summary["ending_equity"], 5.0)

    def test_backtest_executes_sells_before_buys_on_same_open(self):
        candidates = [StockCandidate("000001.SZ", "Alpha"), StockCandidate("000002.SZ", "Beta")]
        bars_by_symbol = {
            "000001.SZ": [
                make_bar("000001.SZ", 1, 9.5, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", 2, 9.5, 10.0, 9.0, 9.5),
                make_bar("000001.SZ", 3, 9.5, 11.0, 9.0, 10.5),
                make_bar("000001.SZ", 4, 10.5, 10.6, 8.0, 8.5),
                make_bar("000001.SZ", 5, 8.5, 8.6, 8.0, 8.5),
            ],
            "000002.SZ": [
                make_bar("000002.SZ", 1, 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", 2, 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", 3, 9.5, 10.0, 9.0, 9.5),
                make_bar("000002.SZ", 4, 9.5, 11.0, 9.0, 10.5),
                make_bar("000002.SZ", 5, 9.0, 9.5, 8.8, 9.1),
            ],
        }
        config = BacktestConfig(
            initial_cash=1_000,
            entry_window=1,
            exit_window=1,
            atr_window=1,
            risk_per_trade=0.1,
            lot_size=1,
            stop_atr_multiple=1.0,
        )

        result = run_backtest(candidates=candidates, bars_by_symbol=bars_by_symbol, config=config)

        self.assertEqual(result.summary["trade_count"], 1)
        self.assertEqual(result.summary["open_positions_count"], 1)
        beta = next(trade for trade in result.trades if trade.symbol == "000002.SZ")
        self.assertEqual(beta.status, "OPEN")
        self.assertEqual(beta.entry_date, date(2026, 1, 5))


class BacktestReportingTests(unittest.TestCase):
    def test_period_returns_are_grouped_from_equity_curve(self):
        points = [
            EquityPoint(date(2026, 1, 31), 100.0, 10.0, 110.0),
            EquityPoint(date(2026, 2, 28), 110.0, 11.0, 121.0),
            EquityPoint(date(2027, 1, 31), 90.0, 10.0, 100.0),
        ]

        monthly = build_period_returns(points, "month", 100.0)
        yearly = build_period_returns(points, "year", 100.0)

        self.assertEqual([item.period for item in monthly], ["2026-01", "2026-02", "2027-01"])
        self.assertAlmostEqual(monthly[0].return_pct, 0.10)
        self.assertAlmostEqual(monthly[1].return_pct, 0.10)
        self.assertEqual([item.period for item in yearly], ["2026", "2027"])
        self.assertAlmostEqual(yearly[0].return_pct, 0.21)

    def test_reporting_writes_output_files_and_legacy_trade_csv(self):
        tmp = case_dir("reporting")
        result = BacktestResult(
            config=BacktestConfig(
                initial_cash=100.0,
                entry_window=2,
                exit_window=2,
                atr_window=1,
                risk_per_trade=0.01,
                lot_size=1,
                stop_atr_multiple=1.0,
            ),
            symbols=[StockCandidate("000001.SZ", "Alpha")],
            trades=[],
            equity_curve=[EquityPoint(date(2026, 1, 2), 100.0, 0.0, 100.0)],
            monthly_returns=[],
            yearly_returns=[],
            summary={
                "symbols_count": 1,
                "trade_count": 0,
                "open_positions_count": 0,
                "total_return": 0.0,
                "annualized_return": 0.0,
                "max_drawdown": 0.0,
                "win_rate": None,
                "profit_factor": None,
                "avg_holding_days": None,
                "ending_equity": 100.0,
            },
        )

        output_dir = write_backtest_output(result, tmp / "runs")
        write_legacy_trades_csv(tmp / "legacy.csv", result)

        self.assertTrue((output_dir / "summary.json").exists())
        self.assertTrue((output_dir / "trades.csv").exists())
        self.assertTrue((output_dir / "equity_curve.csv").exists())
        self.assertTrue((output_dir / "monthly_returns.csv").exists())
        self.assertTrue((output_dir / "yearly_returns.csv").exists())
        summary = json.loads((output_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["summary"]["ending_equity"], 100.0)
        self.assertTrue((tmp / "legacy.csv").exists())


if __name__ == "__main__":
    unittest.main()
