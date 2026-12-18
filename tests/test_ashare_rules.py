from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from vnpy.trader.constant import Direction, Exchange, Offset
from vnpy.trader.object import BarData, TickData

from vnpy_ashare.base import (
    PositionState,
    SelectionContext,
    SignalData,
    UniverseData,
)
from vnpy_ashare.factors import (
    PriceVolumeSetupFactor,
    StaticUniverseFactor,
    calculate_atr,
)
from vnpy_ashare.selection import (
    MovingAverageGuardTurtleSelector,
    RuleBasedTurtleSelector,
)
from vnpy_ashare.strategy import TurtleSignalStrategy
from vnpy_ashare.template import SelectorTemplate, discover_classes
from vnpy_ashare.utility import (
    CHINA_TZ,
    daily_bar,
    split_symbol,
    to_legacy_symbol,
    to_vt_symbol,
)


def make_bar(
    index: int,
    *,
    high: float = 10,
    low: float = 9,
    close: float = 9.5,
    turnover: float = 600_000_000,
) -> BarData:
    return daily_bar(
        symbol="000001",
        exchange=Exchange.SZSE,
        trade_date=date(2025, 1, 1) + timedelta(days=index),
        open_price=close,
        high_price=high,
        low_price=low,
        close_price=close,
        volume=1_000_000,
        turnover=turnover,
        gateway_name="TEST",
    )


def make_atr_bars(count: int = 56, high: float = 10, low: float = 9) -> list[BarData]:
    return [make_bar(index, high=high, low=low, close=9.5) for index in range(count)]


def make_selector_bars(count: int = 121) -> list[BarData]:
    bars: list[BarData] = []
    for index in range(count):
        if index < count - 50:
            close, high, low = 10.0, 10.5, 9.5
        elif index < count - 10:
            close, high, low = 12.0, 12.5, 11.8
        else:
            close, high, low = 13.0, 13.5, 12.5
        if index < count - 55:
            high = 14.0
        bars.append(make_bar(index, high=high, low=low, close=close))
    return bars


class SymbolMappingTests(unittest.TestCase):
    def test_legacy_and_vnpy_suffixes_round_trip(self) -> None:
        pairs = {
            "600000.SH": "600000.SSE",
            "000001.SZ": "000001.SZSE",
            "430001.BJ": "430001.BSE",
        }
        for legacy, vt_symbol in pairs.items():
            with self.subTest(legacy=legacy):
                self.assertEqual(to_vt_symbol(legacy), vt_symbol)
                self.assertEqual(to_legacy_symbol(vt_symbol), legacy)

    def test_plain_code_exchange_heuristics_match_legacy_system(self) -> None:
        self.assertEqual(split_symbol("900901")[1], Exchange.SSE)
        self.assertEqual(split_symbol("920001")[1], Exchange.BSE)
        self.assertEqual(split_symbol("300001")[1], Exchange.SZSE)


class SelectorGoldenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.record = UniverseData(
            symbol="000001",
            exchange=Exchange.SZSE,
            name="Normal",
            market_cap=30_000_000_000,
        )

    def select(self, bars: list[BarData], guard: bool = False):
        selector = (
            MovingAverageGuardTurtleSelector() if guard else RuleBasedTurtleSelector()
        )
        return selector.select(
            date(2026, 1, 1),
            SelectionContext(
                universe=(self.record,), bars_by_symbol={self.record.vt_symbol: bars}
            ),
        )

    def test_original_rule_based_profile_accepts_matching_stock(self) -> None:
        snapshot = self.select(make_selector_bars())
        self.assertEqual(
            [item.vt_symbol for item in snapshot.selected], ["000001.SZSE"]
        )

    def test_requires_120_bars_and_accepts_non_contiguous_dates(self) -> None:
        self.assertEqual(len(self.select(make_selector_bars(119)).selected), 0)
        gapped = make_selector_bars(120)
        for bar in gapped[60:]:
            bar.datetime += timedelta(days=5)
        self.assertEqual(len(self.select(gapped).selected), 1)

    def test_static_filters_and_market_cap_strict_boundary(self) -> None:
        factor = StaticUniverseFactor({"min_market_cap": 20_000_000_000})
        equal_cap = UniverseData("000001", Exchange.SZSE, "A", 20_000_000_000)
        self.assertFalse(factor.evaluate(equal_cap, [], date.today()).passed)
        self.assertFalse(
            factor.evaluate(
                UniverseData("000001", Exchange.SZSE, "ST A", 30_000_000_000),
                [],
                date.today(),
            ).passed
        )
        self.assertFalse(
            factor.evaluate(
                UniverseData("430001", Exchange.BSE, "A", 30_000_000_000),
                [],
                date.today(),
            ).passed
        )
        for status in ("suspended", "delisted", "exclude"):
            with self.subTest(status=status):
                self.assertFalse(
                    factor.evaluate(
                        UniverseData(
                            "000001",
                            Exchange.SZSE,
                            "A",
                            30_000_000_000,
                            status,
                        ),
                        [],
                        date.today(),
                    ).passed
                )

    def test_price_volume_strict_boundaries(self) -> None:
        permissive = PriceVolumeSetupFactor(
            {
                "min_avg_amount_20": 0,
                "min_atr_ratio": 0,
                "max_atr_ratio": 10,
            }
        )

        close_equal_ma50 = [
            make_bar(
                index,
                high=14 if index < 71 else 13,
                low=9,
                close=10 if index < 71 else 12,
            )
            for index in range(121)
        ]
        self.assertFalse(
            permissive.evaluate(self.record, close_equal_ma50, date(2026, 1, 1)).passed
        )

        ma50_equal_ma120 = [
            make_bar(
                index,
                high=70,
                low=9,
                close=11 if index < 71 else (60 if index == 120 else 10),
            )
            for index in range(121)
        ]
        ma50_equal_ma120[-1].high_price = 60.5
        self.assertFalse(
            permissive.evaluate(self.record, ma50_equal_ma120, date(2026, 1, 1)).passed
        )

        amount_equal = make_selector_bars()
        for bar in amount_equal[-20:]:
            bar.turnover = 500_000_000
        self.assertFalse(
            PriceVolumeSetupFactor()
            .evaluate(self.record, amount_equal, date(2026, 1, 1))
            .passed
        )

        atr_boundary = make_selector_bars()
        ratio = calculate_atr(atr_boundary[-21:], 20) / atr_boundary[-1].close_price
        self.assertFalse(
            PriceVolumeSetupFactor({"min_atr_ratio": ratio, "max_atr_ratio": ratio + 1})
            .evaluate(self.record, atr_boundary, date(2026, 1, 1))
            .passed
        )
        self.assertFalse(
            PriceVolumeSetupFactor({"min_atr_ratio": 0, "max_atr_ratio": ratio})
            .evaluate(self.record, atr_boundary, date(2026, 1, 1))
            .passed
        )

    def test_latest_high_equal_to_previous_55_high_is_rejected(self) -> None:
        bars = make_selector_bars()
        bars[-1].high_price = 14.0
        self.assertEqual(len(self.select(bars).before_trend_filter), 0)

    def test_active_breakout_is_filtered_and_later_breakdown_ends_trend(self) -> None:
        bars = make_selector_bars()
        bars[80].high_price = 14.5
        active = self.select(bars)
        self.assertEqual(len(active.before_trend_filter), 1)
        self.assertEqual(len(active.selected), 0)
        self.assertEqual(
            active.excluded_by_active_trend[0].reason, "active_turtle_trend"
        )

        bars[90].low_price = 8.0
        ended = self.select(bars)
        self.assertEqual(len(ended.selected), 1)

    def test_breakout_day_low_does_not_end_new_trend(self) -> None:
        bars = make_selector_bars()
        bars[80].high_price = 14.5
        bars[80].low_price = 8.0
        self.assertEqual(len(self.select(bars).selected), 0)

    def test_ma_guard_profile_keeps_additional_low_rules(self) -> None:
        bars = make_selector_bars()
        self.assertEqual(len(self.select(bars, guard=True).selected), 1)
        bars[-5].low_price = 10.0
        self.assertEqual(len(self.select(bars, guard=True).selected), 0)


class TurtleGoldenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tick_time = datetime(2026, 1, 2, 10, 0, tzinfo=CHINA_TZ)
        self.flat = PositionState("turtle", "000001", Exchange.SZSE)

    def emit(
        self,
        strategy: TurtleSignalStrategy,
        price: float,
        bars: list[BarData],
        position: PositionState | None = None,
        at: datetime | None = None,
    ) -> list[SignalData]:
        tick = TickData(
            symbol="000001",
            exchange=Exchange.SZSE,
            datetime=at or self.tick_time,
            last_price=price,
            gateway_name="ASHARE_MD",
        )
        return strategy.on_tick(tick, bars, position or self.flat)

    def test_buy_requires_strict_55_day_breakout_and_rounds_lots(self) -> None:
        strategy = TurtleSignalStrategy({"account_equity": 100_000})
        bars = make_atr_bars()
        self.assertEqual(self.emit(strategy, 10.5, bars[:54]), [])
        self.assertEqual(self.emit(strategy, 10.0, bars), [])
        signal = self.emit(strategy, 10.5, bars)[0]
        self.assertEqual(
            (signal.direction, signal.offset), (Direction.LONG, Offset.OPEN)
        )
        self.assertEqual(signal.suggested_volume, 500)
        self.assertEqual(signal.suggested_notional, 5_250)
        self.assertAlmostEqual(signal.atr or 0, 1)
        self.assertAlmostEqual(signal.stop_loss or 0, 8.5)

    def test_current_day_bar_is_excluded(self) -> None:
        strategy = TurtleSignalStrategy()
        bars = make_atr_bars()
        current = make_bar(500, high=12, low=9, close=11)
        current.datetime = self.tick_time.replace(hour=0)
        signal = self.emit(strategy, 10.5, bars + [current])[0]
        self.assertEqual(signal.action, "BUY")

    def test_sell_breakdown_is_strict_but_fixed_stop_is_inclusive(self) -> None:
        bars = make_atr_bars(high=10, low=8)
        long = PositionState(
            "turtle", "000001", Exchange.SZSE, status="LONG", shares=500, stop_loss=7.5
        )
        strategy = TurtleSignalStrategy()
        self.assertEqual(self.emit(strategy, 8.0, bars, long), [])
        sell = self.emit(strategy, 7.9, bars, long)[0]
        self.assertEqual((sell.direction, sell.offset), (Direction.SHORT, Offset.CLOSE))

        stop_strategy = TurtleSignalStrategy()
        stopped = PositionState(
            "turtle", "000001", Exchange.SZSE, status="LONG", shares=500, stop_loss=8.5
        )
        self.assertIn(
            "fixed stop loss",
            self.emit(stop_strategy, 8.5, bars, stopped)[0].reason,
        )

    def test_confirmation_window_and_daily_deduplication(self) -> None:
        strategy = TurtleSignalStrategy({"confirm_minutes": 1})
        bars = make_atr_bars()
        self.assertEqual(self.emit(strategy, 10.5, bars), [])
        self.assertEqual(
            self.emit(strategy, 10.6, bars, at=self.tick_time + timedelta(seconds=59)),
            [],
        )
        emitted = self.emit(
            strategy, 10.6, bars, at=self.tick_time + timedelta(minutes=1)
        )
        self.assertEqual(len(emitted), 1)
        self.assertEqual(
            self.emit(strategy, 10.8, bars, at=self.tick_time + timedelta(minutes=2)),
            [],
        )

    def test_confirmation_window_restarts_after_trigger_is_lost(self) -> None:
        strategy = TurtleSignalStrategy({"confirm_minutes": 1})
        bars = make_atr_bars()
        self.assertEqual(self.emit(strategy, 10.5, bars), [])
        self.assertEqual(
            self.emit(
                strategy,
                10.0,
                bars,
                at=self.tick_time + timedelta(seconds=30),
            ),
            [],
        )
        self.assertEqual(
            self.emit(
                strategy,
                10.5,
                bars,
                at=self.tick_time + timedelta(minutes=1),
            ),
            [],
        )
        self.assertEqual(
            len(
                self.emit(
                    strategy,
                    10.5,
                    bars,
                    at=self.tick_time + timedelta(minutes=2),
                )
            ),
            1,
        )


class ExtensionDiscoveryTests(unittest.TestCase):
    def test_discovers_custom_selector_class(self) -> None:
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            folder.joinpath("custom.py").write_text(
                "from vnpy_ashare.template import SelectorTemplate\n"
                "class MySelector(SelectorTemplate):\n"
                "    def select(self, as_of, context): return None\n",
                encoding="utf-8",
            )
            classes = discover_classes(folder, SelectorTemplate)
            self.assertIn("MySelector", classes)


if __name__ == "__main__":
    unittest.main()
