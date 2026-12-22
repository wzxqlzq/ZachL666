"""Fixed weekly schedules, unchanged shared Turtle. Run a separate, no-cash-limit fill diagnostic."""

from types import FunctionType
from vnpy_research.execution import Simulator
from vnpy_research.portfolio import Entitlements, money


class FullFill(Simulator):
    """Give the unchanged fill engine intraday credit and deduct it before marking."""

    def on_open(self, stamp, prices):
        if not self.pending:
            return
        eligible = [
            s
            for s, _ in self.pending.values()
            if s.side == "BUY" and s.symbol in prices and s.time <= stamp
        ]
        advance = 0
        if eligible:
            exe = self.config.execution
            cost = sum(prices[s.symbol] * s.requested for s in eligible)
            need = (
                cost * (1 + exe.slippage_bps / 10000) * (1 + exe.commission_bps / 10000)
            )
            advance = max(0, need + 1 - self.account.cash)
            self.account.cash += advance
        super().on_open(stamp, prices)
        self.account.cash -= advance


class FullRights(Entitlements):
    def open(self, day):
        due = self.subscribe.get(day, [])
        advance = 0
        if due:
            ceiling = sum(
                money(self.owners[a].shares + 1, a.price) * (1 + a.rights)
                for a in due
                if a in self.owners
            )
            advance = max(0, ceiling + 1 - self.account.cash)
            self.account.cash += advance
        super().open(day)
        self.account.cash -= advance


def bound(fn, **overrides):
    # Bind independent globals for this diagnostic only. Do not change the original module.
    return FunctionType(
        fn.__code__,
        dict(fn.__globals__, **overrides),
        fn.__name__,
        fn.__defaults__,
        fn.__closure__,
    )
