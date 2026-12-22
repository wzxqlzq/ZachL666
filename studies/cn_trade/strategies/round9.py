"""One profit-floor overlay, preserving the original F10 and stop priority."""

from studies.cn_trade.strategies.round2 import ExitRule, Trail

CASES = ("F10", "P80")
PROTECT = "profit_floor"


class Exit(ExitRule):
    def __init__(self, fixed, key, actions, slippage_bps):
        assert key in CASES
        super().__init__(fixed, "S5", actions, slippage_bps)
        self.protect = key == "P80"
        self.activation = {}

    def trigger(self, daily, c):
        if not self.protect or not c.shares:
            return super().trigger(daily, c)
        sym = c.bar.vt_symbol
        day = c.closed_at.date()
        if sym not in self.trails:
            self.trails[sym] = Trail(day, c.bar.open_price * self.factor)
            self.activation[sym] = None
        t = self.trails[sym]
        t.advance(c.bar, self.actions.get(sym, ()))
        close = c.bar.close_price
        if not self.activation[sym] and close >= round(1.3 * t.cost, 10):
            self.activation[sym] = day
        original = 0.9 * t.high
        t.floor = max(t.floor, original)
        if self.activation[sym]:
            t.floor = max(t.floor, round(t.cost + 0.8 * (t.high - t.cost), 10))
        if close <= original:
            return "percent_trail", original
        if close <= t.floor:
            return PROTECT, t.floor
        return None
