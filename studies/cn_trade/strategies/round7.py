"""An optional five-session failure exit over the two frozen exits."""

from dataclasses import dataclass
from datetime import date

from studies.cn_trade.strategies.round2 import ExitRule

PAIRS = (("S0", "S0E"), ("F10", "F10E"))
CASES = {
    k: ("S0" if base == "S0" else "S5") for base, alt in PAIRS for k in (base, alt)
}
FAIL = "failed_breakout"


@dataclass
class Upper:
    asof: date
    level: float
    age: int = 0

    def below(self, bar, actions):
        if self.age >= 5:
            return False
        day = bar.datetime.date()
        assert self.asof < day
        for action in actions:
            if self.asof < action.ex <= day:
                self.level = round(self.level * action.multiplier, 10)
        self.age += 1
        self.asof = day
        return bar.close_price < self.level


class Exit(ExitRule):
    def __init__(self, fixed, key, actions, slippage_bps, *, seed=None):
        super().__init__(fixed, CASES[key], actions, slippage_bps)
        self.early = key.endswith("E")
        self.upper = {}
        if seed:
            sym, day, level = seed
            self.upper[sym] = Upper(day, level)

    def on_bar(self, c):
        s = c.bar.vt_symbol
        if not c.shares:
            self.upper.pop(s, None)
        signal = super().on_bar(c)
        if signal and self.early:
            if signal.side == "BUY":
                self.upper[s] = Upper(signal.time.date(), signal.channel)
            else:
                self.upper.pop(s, None)
        return signal

    def trigger(self, daily, c):
        # AtrLong already checks the initial stop. Keep the normal sell on ties.
        event = super().trigger(daily, c)
        if event or not self.early or not c.shares:
            return event
        s = c.bar.vt_symbol
        ref = self.upper[s]
        if ref.below(c.bar, self.actions.get(s, ())):
            return FAIL, ref.level
        return None
