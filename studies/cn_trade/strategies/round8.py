"""C10 differs from the registered 005/H10 only in the confirmation price."""

from vnpy_research.strategies import Turtle
from studies.cn_trade.strategies.round2 import Trail
from studies.cn_trade.strategies.round3 import Exit as Previous

CASES = ("S0", "F10", "H10", "C10")


class Exit(Previous):
    def __init__(self, fixed, key, actions, slippage_bps):
        assert key in CASES
        self.confirm = key == "C10"
        super().__init__(fixed, "H10" if self.confirm else key, actions, slippage_bps)

    def trigger(self, daily, c):
        if not self.confirm or not c.shares:
            return super().trigger(daily, c)
        sym = c.bar.vt_symbol
        day = c.closed_at.date()
        if sym not in self.trails:
            self.trails[sym] = Trail(day, c.bar.open_price * self.factor)
            self.activation[sym] = None
        t = self.trails[sym]
        t.advance(c.bar, self.actions.get(sym, ()))
        if sym not in self.armed:
            if c.bar.close_price < round(t.cost * 1.10, 10):
                return Turtle.trigger(self, daily, c)
            self.armed.add(sym)
            self.activation[sym] = day
        t.floor = max(t.floor, t.high * 0.90)
        if c.bar.close_price <= t.floor:
            return "percent_trail", t.floor
        return None
