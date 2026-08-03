import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backtest.types import BacktestConfig, BacktestResult
from selector_strategy_compare import build_comparison_row, resolve_selector_profiles


class SelectorStrategyCompareTests(unittest.TestCase):
    def test_resolve_selector_profiles_defaults_to_all_profiles(self):
        settings = {
            "profiles": {
                "rule_based": {"type": "rule_based", "config": {}},
                "candidate_pool": {"type": "csv", "config": {}},
            }
        }

        self.assertEqual(resolve_selector_profiles(None, settings), ["rule_based", "candidate_pool"])
        self.assertEqual(resolve_selector_profiles(["all"], settings), ["rule_based", "candidate_pool"])

    def test_resolve_selector_profiles_accepts_commas_and_validates_names(self):
        settings = {
            "profiles": {
                "alpha": {"type": "rule_based", "config": {}},
                "beta": {"type": "rule_based", "config": {}},
            }
        }

        self.assertEqual(resolve_selector_profiles(["alpha,beta"], settings), ["alpha", "beta"])
        with self.assertRaises(ValueError):
            resolve_selector_profiles(["alpha", "missing"], settings)

    def test_build_comparison_row_maps_summary_metrics(self):
        result = BacktestResult(
            config=BacktestConfig(
                initial_cash=1_000_000,
                entry_window=55,
                exit_window=20,
                atr_window=20,
                risk_per_trade=0.01,
            ),
            symbols=[],
            trades=[],
            equity_curve=[],
            monthly_returns=[],
            yearly_returns=[],
            summary={
                "symbols_count": 12,
                "trade_count": 3,
                "open_positions_count": 1,
                "total_return": 0.2,
                "annualized_return": 0.1,
                "max_drawdown": 0.05,
                "win_rate": 0.4,
                "profit_factor": 1.5,
                "avg_holding_days": 8.0,
                "ending_equity": 1_200_000,
                "weekly_selection_runs": 4,
                "avg_weekly_preselection_count": 6.0,
                "avg_weekly_selected_count": 3.0,
                "max_weekly_selected_count": 5,
                "ever_selected_count": 9,
                "trade_calendar_days": 20,
            },
            missing_symbols=["000001.SZ"],
        )

        row = build_comparison_row(
            profile_name="rule_based",
            selector_type="rule_based",
            result=result,
            output_dir=Path("runs/rule_based"),
        )

        self.assertEqual(row["profile"], "rule_based")
        self.assertEqual(row["selector_type"], "rule_based")
        self.assertEqual(row["universe_symbols"], 12)
        self.assertEqual(row["missing_bars"], 1)
        self.assertEqual(row["total_return"], 0.2)
        self.assertEqual(row["output_dir"], "runs/rule_based")


if __name__ == "__main__":
    unittest.main()
