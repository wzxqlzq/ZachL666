import csv
from datetime import date
from pathlib import Path

from interfaces import MarketDataProvider
from market_cap import market_cap_value
from models import Bar, StockCandidate, StockSelectionDetails


class CsvStockSelector:
    def __init__(self, csv_path: str):
        self.csv_path = Path(csv_path)

    def select(self, as_of: date) -> list[StockCandidate]:
        return self.select_with_details(as_of).selected

    def select_with_details(self, as_of: date) -> StockSelectionDetails:
        del as_of
        candidates = self._load_candidates()
        return StockSelectionDetails(
            before_trend_filter=candidates,
            selected=candidates,
            excluded_by_active_trend=[],
        )

    def _load_candidates(self) -> list[StockCandidate]:
        if not self.csv_path.exists():
            return []

        candidates: list[StockCandidate] = []
        with self.csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                symbol = (row.get("symbol") or "").strip()
                if not symbol:
                    continue
                if self._is_excluded(row):
                    continue
                candidates.append(
                    StockCandidate(
                        symbol=symbol,
                        name=(row.get("name") or "").strip(),
                        reason=(row.get("reason") or "csv_candidate").strip(),
                    )
                )
        return candidates

    def _is_excluded(self, row: dict[str, str]) -> bool:
        name = row.get("name") or ""
        status = (row.get("status") or "").strip().lower()
        if "ST" in name.upper():
            return True
        return status in {"suspended", "delisted", "exclude"}


class RuleBasedStockSelector:
    candidate_reason = "rule_based_turtle_universe"

    def __init__(
        self,
        universe_csv_path: str,
        market_data: MarketDataProvider,
        min_avg_amount_20: float = 500_000_000,
        min_atr_ratio: float = 0.03,
        max_atr_ratio: float = 0.07,
        min_market_cap: float = 20_000_000_000,
        eligible_symbols: set[str] | None = None,
        market_cap_provider=None,
    ):
        self.universe_csv_path = Path(universe_csv_path)
        self.market_data = market_data
        self.min_avg_amount_20 = min_avg_amount_20
        self.min_atr_ratio = min_atr_ratio
        self.max_atr_ratio = max_atr_ratio
        self.min_market_cap = min_market_cap
        self.eligible_symbols = eligible_symbols
        self.market_cap_provider = market_cap_provider

    def select(self, as_of: date) -> list[StockCandidate]:
        return self.select_with_details(as_of).selected

    def select_with_details(self, as_of: date) -> StockSelectionDetails:
        before_trend_filter: list[StockCandidate] = []
        selected: list[StockCandidate] = []
        excluded_by_active_trend: list[StockCandidate] = []
        for stock in self._load_universe():
            symbol = stock["symbol"]
            if self.eligible_symbols is not None and symbol not in self.eligible_symbols:
                continue
            if self._is_excluded(stock):
                continue
            if self._is_beijing(stock):
                continue
            if self._market_cap(stock, as_of) <= self.min_market_cap:
                continue

            bars = self.market_data.load_daily_bars(symbol, end_date=as_of)
            if not self._passes_simple_price_and_volume_rules(bars):
                continue

            candidate = StockCandidate(
                symbol=symbol,
                name=stock.get("name", ""),
                reason=self.candidate_reason,
            )
            before_trend_filter.append(candidate)
            if self._is_waiting_for_next_breakout(bars):
                selected.append(candidate)
            else:
                excluded_by_active_trend.append(
                    StockCandidate(
                        symbol=symbol,
                        name=stock.get("name", ""),
                        reason="active_turtle_trend",
                    )
                )
        return StockSelectionDetails(
            before_trend_filter=before_trend_filter,
            selected=selected,
            excluded_by_active_trend=excluded_by_active_trend,
        )

    def _load_universe(self) -> list[dict[str, str]]:
        if not self.universe_csv_path.exists():
            return []
        with self.universe_csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            return [
                {key: (value or "").strip() for key, value in row.items()}
                for row in csv.DictReader(f)
                if (row.get("symbol") or "").strip()
            ]

    def _is_beijing(self, row: dict[str, str]) -> bool:
        symbol = row.get("symbol", "")
        exchange = row.get("exchange", "").upper()
        return symbol.endswith(".BJ") or exchange in {"BJ", "BSE", "BEIJING"}

    def _is_excluded(self, row: dict[str, str]) -> bool:
        name = row.get("name") or ""
        status = (row.get("status") or "").strip().lower()
        if "ST" in name.upper():
            return True
        return status in {"suspended", "delisted", "exclude"}

    def _market_cap(self, row: dict[str, str], as_of: date | None = None) -> float:
        if self.market_cap_provider is not None and as_of is not None:
            return self.market_cap_provider.market_cap(row.get("symbol", ""), as_of)
        return market_cap_value(row)

    def _passes_price_and_volume_rules(self, bars: list[Bar]) -> bool:
        return self._passes_simple_price_and_volume_rules(bars) and self._is_waiting_for_next_breakout(bars)

    def _passes_simple_price_and_volume_rules(self, bars: list[Bar]) -> bool:
        if len(bars) < 120:
            return False

        latest = bars[-1]
        closes = [bar.close for bar in bars]
        ma50 = sum(closes[-50:]) / 50
        ma120 = sum(closes[-120:]) / 120
        amount20 = sum(self._amount(bar) for bar in bars[-20:]) / 20
        atr20 = self._atr(bars[-21:])
        prev55_high = max(bar.high for bar in bars[-56:-1])

        return all(
            [
                latest.close > ma50,
                ma50 > ma120,
                amount20 > self.min_avg_amount_20,
                self.min_atr_ratio < atr20 / latest.close < self.max_atr_ratio,
                latest.high < prev55_high,
            ]
        )

    def _is_waiting_for_next_breakout(self, bars: list[Bar]) -> bool:
        active_trend = False
        for index, current in enumerate(bars):
            started_or_extended_today = False
            if index >= 55:
                previous_55_high = max(bar.high for bar in bars[index - 55 : index])
                if current.high > previous_55_high:
                    active_trend = True
                    started_or_extended_today = True
            if active_trend and not started_or_extended_today and index >= 20:
                previous_20_low = min(bar.low for bar in bars[index - 20 : index])
                if current.low < previous_20_low:
                    active_trend = False
        return not active_trend

    def _amount(self, bar: Bar) -> float:
        return bar.amount if bar.amount is not None else bar.close * bar.volume

    def _atr(self, bars: list[Bar]) -> float:
        true_ranges: list[float] = []
        for previous, current in zip(bars, bars[1:]):
            true_ranges.append(
                max(
                    current.high - current.low,
                    abs(current.high - previous.close),
                    abs(current.low - previous.close),
                )
            )
        return sum(true_ranges[-20:]) / 20


class MovingAverageGuardRuleBasedStockSelector(RuleBasedStockSelector):
    candidate_reason = "rule_based_ma_guard_turtle_universe"

    def _passes_simple_price_and_volume_rules(self, bars: list[Bar]) -> bool:
        if not super()._passes_simple_price_and_volume_rules(bars):
            return False

        closes = [bar.close for bar in bars]
        ma50 = sum(closes[-50:]) / 50
        ma120 = sum(closes[-120:]) / 120
        low20 = min(bar.low for bar in bars[-20:])
        low10 = min(bar.low for bar in bars[-10:])
        return low20 > ma120 and low10 > ma50
