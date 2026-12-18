"""Built-in selector profiles."""

import csv
from datetime import date, datetime
from pathlib import Path

from .base import CandidateData, SelectionContext, SelectionSnapshot
from .factors import (
    InactiveTurtleTrendFactor,
    MovingAverageGuardFactor,
    PriceVolumeSetupFactor,
    StaticUniverseFactor,
)
from .template import FactorTemplate, SelectorTemplate
from .utility import CHINA_TZ, split_symbol


class RuleBasedTurtleSelector(SelectorTemplate):
    """Legacy rule-based selector implemented as an ordered factor pipeline."""

    selector_name = "rule_based"
    candidate_reason = "rule_based_turtle_universe"
    min_avg_amount_20: float = 500_000_000
    min_atr_ratio: float = 0.03
    max_atr_ratio: float = 0.07
    min_market_cap: float = 20_000_000_000
    parameters = (
        "selector_name",
        "min_avg_amount_20",
        "min_atr_ratio",
        "max_atr_ratio",
        "min_market_cap",
    )

    def __init__(self, setting: dict | None = None) -> None:
        super().__init__(setting)
        self.preselection_factors: list[FactorTemplate] = [
            StaticUniverseFactor({"min_market_cap": self.min_market_cap}),
            PriceVolumeSetupFactor(
                {
                    "min_avg_amount_20": self.min_avg_amount_20,
                    "min_atr_ratio": self.min_atr_ratio,
                    "max_atr_ratio": self.max_atr_ratio,
                }
            ),
        ]
        self.final_factors: list[FactorTemplate] = [InactiveTurtleTrendFactor()]

    def select(self, as_of: date, context: SelectionContext) -> SelectionSnapshot:
        before: list[CandidateData] = []
        selected: list[CandidateData] = []
        excluded: list[CandidateData] = []

        for record in context.universe:
            bars = sorted(
                [
                    bar
                    for bar in context.bars_by_symbol.get(record.vt_symbol, [])
                    if bar.datetime.date() <= as_of
                ],
                key=lambda item: item.datetime,
            )
            if not all(
                factor.evaluate(record, bars, as_of).passed
                for factor in self.preselection_factors
            ):
                continue

            candidate = CandidateData(
                symbol=record.symbol,
                exchange=record.exchange,
                name=record.name,
                reason=self.candidate_reason,
            )
            before.append(candidate)
            if all(
                factor.evaluate(record, bars, as_of).passed
                for factor in self.final_factors
            ):
                selected.append(candidate)
            else:
                excluded.append(
                    CandidateData(
                        symbol=record.symbol,
                        exchange=record.exchange,
                        name=record.name,
                        reason="active_turtle_trend",
                    )
                )

        return SelectionSnapshot(
            selector_name=self.selector_name,
            as_of=as_of,
            before_trend_filter=tuple(before),
            selected=tuple(selected),
            excluded_by_active_trend=tuple(excluded),
            created_at=datetime.now(CHINA_TZ),
        )


class MovingAverageGuardTurtleSelector(RuleBasedTurtleSelector):
    selector_name = "rule_based_ma_guard"
    candidate_reason = "rule_based_ma_guard_turtle_universe"

    def __init__(self, setting: dict | None = None) -> None:
        super().__init__(setting)
        self.preselection_factors.append(MovingAverageGuardFactor())


class CsvSelector(SelectorTemplate):
    selector_name = "csv"
    csv_path = ""
    parameters = ("selector_name", "csv_path")

    def select(self, as_of: date, context: SelectionContext) -> SelectionSnapshot:
        del context
        candidates: list[CandidateData] = []
        path = Path(self.csv_path)
        if path.exists():
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    raw_symbol = (row.get("symbol") or "").strip()
                    name = (row.get("name") or "").strip()
                    status = (row.get("status") or "").strip().lower()
                    if not raw_symbol or "ST" in name.upper():
                        continue
                    if status in {"suspended", "delisted", "exclude"}:
                        continue
                    try:
                        symbol, exchange = split_symbol(raw_symbol)
                    except ValueError:
                        continue
                    candidates.append(
                        CandidateData(
                            symbol=symbol,
                            exchange=exchange,
                            name=name,
                            reason=(row.get("reason") or "csv_candidate").strip(),
                        )
                    )
        items = tuple(candidates)
        return SelectionSnapshot(
            selector_name=self.selector_name,
            as_of=as_of,
            before_trend_filter=items,
            selected=items,
            excluded_by_active_trend=(),
            created_at=datetime.now(CHINA_TZ),
        )


BUILTIN_SELECTORS: dict[str, type[SelectorTemplate]] = {
    cls.__name__: cls
    for cls in (RuleBasedTurtleSelector, MovingAverageGuardTurtleSelector, CsvSelector)
}
