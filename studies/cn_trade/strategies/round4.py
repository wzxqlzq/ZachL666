"""One change at a time around the previously frozen G3C rule."""

from dataclasses import replace
from studies.cn_trade.strategies.round3 import CASES as PREVIOUS, Exit as PriorExit
from studies.cn_trade.strategies.round2 import Trail

FROZEN = ("S0", "F10", "G3C", "A30_12")
G = PREVIOUS["G3C"]
CASES = {k: PREVIOUS[k] for k in FROZEN}
CASES.update(
    {
        "W15": replace(G, name="初段回撤 15%", steps=(15, 12, 8)),
        "W20": replace(G, name="初段回撤 20%", steps=(20, 12, 8)),
        "T20": replace(G, name="首次收紧在涨 20%", levels=(20, 60)),
        "T40": replace(G, name="首次收紧在涨 40%", levels=(40, 60)),
        "V3": replace(
            G, name="涨 60% 后用 3 ATR20", steps=(18, 12), family="高盈利 ATR"
        ),
    }
)
SCENARIOS = {
    "base": (5, ()),
    "double": (10, ()),
    "drop938": (5, ("600938.SSE",)),
    "drop988": (5, ("601988.SSE",)),
    "dropBoth": (5, ("600938.SSE", "601988.SSE")),
}


class Exit(PriorExit):
    def __init__(self, fixed, key, actions, slippage_bps):
        super().__init__(fixed, key if key in FROZEN else "G3C", actions, slippage_bps)
        self.spec = CASES[key]
        self.volatility = key == "V3"
        self.final_stage = {}

    def trigger(self, daily, c):
        if not c.shares or not self.spec.steps:
            return super().trigger(daily, c)
        sym = c.bar.vt_symbol
        day = c.closed_at.date()
        if sym not in self.trails:
            self.trails[sym] = Trail(day, c.bar.open_price * self.factor)
            self.final_stage[sym] = None
        t = self.trails[sym]
        t.advance(c.bar, self.actions.get(sym, ()))
        step = sum(t.high >= t.cost * (1 + x / 100) for x in self.spec.levels)
        if step == 2 and self.final_stage[sym] is None:
            self.final_stage[sym] = day
        use_atr = self.volatility and step == 2
        level = (
            t.high - 3 * self.atr(daily)
            if use_atr
            else t.high * (1 - self.spec.steps[step] / 100)
        )
        t.floor = max(t.floor, level)
        if c.bar.close_price <= t.floor:
            return ("atr_trail" if use_atr else "tiered_trail", t.floor)
        return None
