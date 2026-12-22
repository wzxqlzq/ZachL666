"""Change only exits. The engine still owns cash, risk sizing, order fills and stops."""

from dataclasses import dataclass, replace
from datetime import date
from vnpy_research.strategies import Turtle

LABELS = {
    "S0": "20日低点（基准）",
    "S1": "10日低点",
    "S2": "30日低点",
    "S3": "3 ATR 移动止损",
    "S4": "4 ATR 移动止损",
    "S5": "高点回撤10%",
    "S6": "高点回撤15%",
    "S7": "分级移动止盈",
    "S8": "20日时间止损",
}
RULES = {
    "channel": "S0/S1/S2 close < prior 20/10/30 lows",
    "atr": "S3/S4 close <= ratcheted high since entry minus 3/4 prior ATR20",
    "percent": "S5/S6 close <= 90%/85% of the highest high since entry",
    "tier": "S7 15% below high, tightening to 10% and 7% at +20% and +50% peak gain",
    "time": "S8 S0 plus close <= adjusted fill on and after the 20th tradable holding day",
    "common": "2 ATR20 fixed stop first. EOD signal after today's high, fill next tradable open.",
}


@dataclass
class Trail:
    previous: date
    cost: float
    high: float = 0.0
    floor: float = 0.0
    age: int = 0

    def advance(self, bar, events):
        day = bar.datetime.date()
        for a in events:
            if self.previous < a.ex <= day:
                for field in ("cost", "high", "floor"):
                    setattr(self, field, round(getattr(self, field) * a.multiplier, 10))
        self.high = max(self.high, bar.high_price)
        self.age += 1
        self.previous = day


class ExitRule(Turtle):
    def __init__(self, fixed, key, actions, slippage_bps):
        assert key in LABELS
        super().__init__(replace(fixed, exit_window={"S1": 10, "S2": 30}.get(key, 20)))
        self.key = key
        self.actions = actions
        self.factor = 1 + slippage_bps / 10000
        self.trails = {}

    def on_bar(self, c):
        sym = c.bar.vt_symbol
        if not c.shares:
            self.trails.pop(sym, None)
        signal = super().on_bar(c)
        if signal and signal.side == "SELL":
            self.trails.pop(sym, None)
        return signal

    def trigger(self, daily, c):
        if not c.shares or self.key in ("S0", "S1", "S2"):
            return super().trigger(daily, c)
        sym = c.bar.vt_symbol
        if sym not in self.trails:
            # The first bar with shares is the actual fill day, including any delay.
            self.trails[sym] = Trail(c.closed_at.date(), c.bar.open_price * self.factor)
        t = self.trails[sym]
        t.advance(c.bar, self.actions.get(sym, ()))
        px = c.bar.close_price
        if self.key == "S8":
            base = super().trigger(daily, c)
            if base:
                return base
            if t.age >= 20 and px <= t.cost:
                return "time_stop", t.cost
            return None
        if self.key in ("S3", "S4"):
            multiple = 3 if self.key == "S3" else 4
            level = t.high - multiple * self.atr(daily)
            why = "atr_trail"
        else:
            if self.key == "S7":
                gap = (
                    0.07
                    if t.high >= 1.5 * t.cost
                    else 0.10
                    if t.high >= 1.2 * t.cost
                    else 0.15
                )
                why = "tiered_trail"
            else:
                gap = 0.10 if self.key == "S5" else 0.15
                why = "percent_trail"
            level = t.high * (1 - gap)
        t.floor = max(t.floor, level)
        return (why, t.floor) if px <= t.floor else None
