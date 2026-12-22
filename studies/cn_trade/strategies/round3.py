"""Round three. Exit parameters are in percentage points of the adjusted price."""

from dataclasses import dataclass
from vnpy_research.strategies import Turtle
from studies.cn_trade.strategies.round2 import Trail

GAPS = (6, 8, 10, 12, 15, 18, 20)
STARTS = (10, 20, 30)
LEVELS = ((10, 30), (20, 50), (30, 60))
TIERS = {"A": (12, 8, 6), "B": (15, 10, 7), "C": (18, 12, 8)}
PRIMARY = ("S0", "F10", "A10_10", "A20_10", "A30_10")


@dataclass(frozen=True)
class Spec:
    name: str
    family: str
    start: int = 0
    gap: int = 0
    levels: tuple = ()
    steps: tuple = ()


def build():
    rules = {"S0": Spec("海龟 20 日低点", "原海龟")}
    for gap in GAPS:
        rules[f"F{gap:02d}"] = Spec(f"买入即跟踪 · 回撤 {gap}%", "固定", gap=gap)
    for t in STARTS:
        for gap in GAPS:
            rules[f"A{t}_{gap:02d}"] = Spec(
                f"涨 {t}% 后 · 回撤 {gap}%", "盈利后启动", t, gap
            )
    for i, (x, y) in enumerate(LEVELS, 1):
        for code, (a, b, c) in TIERS.items():
            rules[f"G{i}{code}"] = Spec(
                f"涨 {x}/{y}% · 回撤 {a}/{b}/{c}%",
                "分级",
                levels=(x, y),
                steps=(a, b, c),
            )
    for t in STARTS:
        rules[f"H{t}"] = Spec(f"先用海龟 · 涨 {t}% 后回撤 10%", "切换", t, 10)
    return rules


CASES = build()


class Exit(Turtle):
    def __init__(self, fixed, key, actions, slippage_bps):
        super().__init__(fixed)
        self.spec = CASES[key]
        self.actions = actions
        self.factor = 1 + slippage_bps / 10000
        self.trails = {}
        self.armed = set()
        self.activation = {}

    def reset(self, sym):
        self.trails.pop(sym, None)
        self.armed.discard(sym)

    def on_bar(self, c):
        sym = c.bar.vt_symbol
        if not c.shares:
            self.reset(sym)
        # Keep the original order of precedence: fixed stop first.
        signal = super().on_bar(c)
        if signal and signal.side == "SELL":
            self.reset(sym)
        return signal

    def trigger(self, daily, c):
        rule = self.spec
        if not c.shares or rule.family == "原海龟":
            return super().trigger(daily, c)
        sym = c.bar.vt_symbol
        day = c.closed_at.date()
        if sym not in self.trails:
            self.trails[sym] = Trail(day, c.bar.open_price * self.factor)
            self.activation[sym] = None
        t = self.trails[sym]
        t.advance(c.bar, self.actions.get(sym, ()))
        if sym not in self.armed:
            if rule.start and t.high < t.cost * (1 + rule.start / 100):
                return super().trigger(daily, c) if rule.family == "切换" else None
            self.armed.add(sym)
            self.activation[sym] = day
        gap = rule.gap
        if rule.steps:
            reached = sum(t.high >= t.cost * (1 + x / 100) for x in rule.levels)
            gap = rule.steps[reached]
        t.floor = max(t.floor, t.high * (1 - gap / 100))
        if c.bar.close_price <= t.floor:
            return ("tiered_trail" if rule.steps else "percent_trail", t.floor)
        return None
