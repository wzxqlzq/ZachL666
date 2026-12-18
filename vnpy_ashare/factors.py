"""Built-in factors preserving the legacy weekly selection rules."""

from datetime import date

from vnpy.trader.constant import Exchange
from vnpy.trader.object import BarData

from .base import FactorResult, UniverseData
from .template import FactorTemplate


def calculate_atr(bars: list[BarData], window: int) -> float:
    true_ranges: list[float] = []
    for previous, current in zip(bars, bars[1:], strict=False):
        true_ranges.append(
            max(
                current.high_price - current.low_price,
                abs(current.high_price - previous.close_price),
                abs(current.low_price - previous.close_price),
            )
        )
    return sum(true_ranges[-window:]) / window


class StaticUniverseFactor(FactorTemplate):
    factor_name = "static_universe"
    min_market_cap: float = 20_000_000_000
    parameters = ("min_market_cap",)

    def evaluate(
        self,
        record: UniverseData,
        bars: list[BarData],
        as_of: date,
    ) -> FactorResult:
        del bars, as_of
        status = record.status.strip().lower()
        if "ST" in record.name.upper():
            return FactorResult(self.factor_name, False, reason="st_stock")
        if status in {"suspended", "delisted", "exclude"}:
            return FactorResult(self.factor_name, False, reason=status)
        if record.exchange == Exchange.BSE:
            return FactorResult(self.factor_name, False, reason="beijing_exchange")
        if record.market_cap <= self.min_market_cap:
            return FactorResult(
                self.factor_name,
                False,
                value=record.market_cap,
                reason="market_cap_not_above_threshold",
            )
        return FactorResult(self.factor_name, True, value=record.market_cap)


class PriceVolumeSetupFactor(FactorTemplate):
    factor_name = "price_volume_setup"
    min_avg_amount_20: float = 500_000_000
    min_atr_ratio: float = 0.03
    max_atr_ratio: float = 0.07
    parameters = ("min_avg_amount_20", "min_atr_ratio", "max_atr_ratio")

    def evaluate(
        self,
        record: UniverseData,
        bars: list[BarData],
        as_of: date,
    ) -> FactorResult:
        del record, as_of
        if len(bars) < 120:
            return FactorResult(
                self.factor_name, False, value=len(bars), reason="insufficient_history"
            )

        latest = bars[-1]
        closes = [bar.close_price for bar in bars]
        ma50 = sum(closes[-50:]) / 50
        ma120 = sum(closes[-120:]) / 120
        amount20 = (
            sum(
                bar.turnover if bar.turnover else bar.close_price * bar.volume
                for bar in bars[-20:]
            )
            / 20
        )
        atr20 = calculate_atr(bars[-21:], 20)
        atr_ratio = atr20 / latest.close_price
        previous_55_high = max(bar.high_price for bar in bars[-56:-1])

        passed = all(
            [
                latest.close_price > ma50,
                ma50 > ma120,
                amount20 > self.min_avg_amount_20,
                self.min_atr_ratio < atr_ratio < self.max_atr_ratio,
                latest.high_price < previous_55_high,
            ]
        )
        value = (
            f"close={latest.close_price:.4f},ma50={ma50:.4f},ma120={ma120:.4f},"
            f"amount20={amount20:.2f},atr_ratio={atr_ratio:.6f},prev55={previous_55_high:.4f}"
        )
        return FactorResult(
            self.factor_name,
            passed,
            value=value,
            reason="" if passed else "price_volume_setup_failed",
        )


class MovingAverageGuardFactor(FactorTemplate):
    factor_name = "moving_average_guard"

    def evaluate(
        self,
        record: UniverseData,
        bars: list[BarData],
        as_of: date,
    ) -> FactorResult:
        del record, as_of
        if len(bars) < 120:
            return FactorResult(
                self.factor_name, False, value=len(bars), reason="insufficient_history"
            )
        closes = [bar.close_price for bar in bars]
        ma50 = sum(closes[-50:]) / 50
        ma120 = sum(closes[-120:]) / 120
        low20 = min(bar.low_price for bar in bars[-20:])
        low10 = min(bar.low_price for bar in bars[-10:])
        passed = low20 > ma120 and low10 > ma50
        return FactorResult(
            self.factor_name,
            passed,
            value=f"low20={low20:.4f},ma120={ma120:.4f},low10={low10:.4f},ma50={ma50:.4f}",
            reason="" if passed else "moving_average_guard_failed",
        )


class InactiveTurtleTrendFactor(FactorTemplate):
    factor_name = "inactive_turtle_trend"

    def evaluate(
        self,
        record: UniverseData,
        bars: list[BarData],
        as_of: date,
    ) -> FactorResult:
        del record, as_of
        active_trend = False
        for index, current in enumerate(bars):
            started_or_extended_today = False
            if index >= 55:
                previous_55_high = max(
                    bar.high_price for bar in bars[index - 55 : index]
                )
                if current.high_price > previous_55_high:
                    active_trend = True
                    started_or_extended_today = True
            if active_trend and not started_or_extended_today and index >= 20:
                previous_20_low = min(bar.low_price for bar in bars[index - 20 : index])
                if current.low_price < previous_20_low:
                    active_trend = False
        return FactorResult(
            self.factor_name,
            not active_trend,
            value="inactive" if not active_trend else "active",
            reason="" if not active_trend else "active_turtle_trend",
        )
