"""Frozen round-one entries and exits. AtrLong owns stops and sizing."""

from dataclasses import replace

from vnpy_research.config import DualMASettings, TurtleSettings
from vnpy_research.strategies import AtrLong, Context, DualMA, Turtle

ENTRIES = {
    "high55": "55日突破",
    "high20": "20日突破",
    "trend": "均线趋势",
    "pullback": "上升趋势回踩",
    "direct": "入选直接买入",
}
EXITS = {"low20": "20日低点", "ma": "双均线"}
CASES = {
    f"T{i}": pair
    for i, pair in enumerate(
        [(buy, sell) for buy in ENTRIES if buy != "direct" for sell in EXITS]
        + [("direct", "low20")]
    )
}


class Rules(AtrLong):
    def __init__(self, fixed: TurtleSettings, buy: str, sell: str):
        self.buy, self.sell = buy, sell
        entry = {"high55": 55, "high20": 20, "trend": 30, "pullback": 60, "direct": 1}[
            buy
        ]
        # The engine keeps max(entry, exit, ATR+1) previous bars.
        self.cfg = replace(
            fixed, entry_window=entry, exit_window={"low20": 20, "ma": 30}[sell]
        )
        self.channel = Turtle(self.cfg)
        self.trend = DualMA(DualMASettings(fast=10, slow=30))

    def trigger(self, daily: list, context: Context) -> tuple[str, float] | None:
        if context.shares:
            model = self.channel if self.sell == "low20" else self.trend
            return model.trigger(daily, context)
        if self.buy.startswith("high"):
            return self.channel.trigger(daily, context)
        if self.buy == "trend":
            return self.trend.trigger(daily, context)
        if self.buy == "direct":
            return "eligible", context.bar.close_price
        ma20 = sum(b.close_price for b in daily[-20:]) / 20
        ma60 = sum(b.close_price for b in daily[-60:]) / 60
        if ma20 > ma60 and context.bar.low_price <= ma20 < context.bar.close_price:
            return "pullback", ma20
        return None
