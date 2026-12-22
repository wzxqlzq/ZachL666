"""Exposure, trend and time rules for the fixed 601288 comparisons."""

from dataclasses import dataclass
from statistics import fmean

from .adaptive import AdaptiveEngine
from .decade import BASE, DESIGNS, DecadeGrid, Setting, SHALLOW, exit_price
from .ladders import down, up


@dataclass(frozen=True)
class Policy:
    setting: Setting
    trend: str = ""
    decay: bool = False


def policy(title, core=0, trend="", decay=False):
    return Policy(
        Setting(
            title,
            weights=tuple((1 - core) * w for w in SHALLOW),
            core=core,
            aged="release",
        ),
        trend,
        decay,
    )


POLICIES = {
    "hold": Policy(DESIGNS["hold"]),
    "shallow": Policy(DESIGNS["shallow"]),
    "blend": policy("原组合"),
    "core30": policy("30% 底仓", 0.3),
    "core50": policy("50% 底仓", 0.5),
    "widen": policy("趋势拉宽", trend="widen"),
    "ride": policy("浅档跟涨", trend="ride"),
    "decay": policy("递减卖价", decay=True),
    "both": policy("跟涨＋递减", trend="ride", decay=True),
    "half_ride": policy("50% 底仓＋跟涨", 0.5, "ride"),
    "third_both": policy("30% 底仓＋跟涨递减", 0.3, "ride", True),
    "half_both": policy("50% 底仓＋跟涨递减", 0.5, "ride", True),
}


def direction(history):
    if len(history) < 30:
        raise ValueError("Insufficient trend history")
    ratio = round(fmean(history[-10:]) / fmean(history[-30:]), 12)
    return 1 if ratio >= 1.01 else -1 if ratio <= 0.99 else 0


def speed(state, atr, mid):
    return 2 if state < 0 or atr >= 0.015 * mid else 1


def decayed_ask(box, entry, dividend, units):
    if units >= 60:
        return up(box)
    return max(up(box), up(entry * (1 + (0.01, 0.005, 0)[units // 20]) - dividend))


class PhaseGrid(DecadeGrid):
    def on_init(self):
        super().on_init()
        self.age_units = {}

    def on_trade(self, trade):
        super().on_trade(trade)
        leg = self.orders[trade.vt_orderid].reference
        if leg in self.lots:
            self.age_units[leg] = 0
        else:
            self.age_units.pop(leg)

    def quote(self, atr, mark, event):
        e = self.strategy_engine
        change = e.policy
        if not change.trend and not change.decay:
            return super().quote(atr, mark, event)
        self.cancel_all()
        p = self.rule
        if event == "first":
            past = list(self.history)
            self.center = min(self.mid, fmean(past[-p.lookback :]))
            self.mark10 = mark
            state = direction(past)
            self.trend = state if change.trend else 0
            if change.decay:
                for leg in self.lots:
                    self.age_units[leg] += speed(state, atr, self.mid)
        equity = self.get_cash_available() + mark * self.get_pos(self.vt)
        cross = min(e.session.upper, down(self.mark10 * 1.02))
        if p.core and "core" not in self.lots:
            e.bid("core", cross, equity)
        step = max(0.01, atr / 2, self.mid * p.rate)
        for i in (3, 2, 1):
            leg = f"r{i}"
            lot = self.lots.get(leg)
            follow = i == 1 and change.trend == "ride" and self.trend == 1
            if lot is None:
                if i != 1 or self.trend != -1:
                    e.bid(
                        leg, cross if follow else down(self.center - i * step), equity
                    )
            elif lot.day < e.day and not follow:
                box = self.mid + (4 - i) * step * (2 if self.trend == 1 else 1)
                if change.decay:
                    ask = decayed_ask(
                        box, lot.entry, self.accrued[leg], self.age_units[leg]
                    )
                else:
                    ask = exit_price(
                        p,
                        i,
                        box,
                        lot.entry,
                        self.accrued[leg],
                        self.session_no - self.opened[leg],
                    )
                e.ask(leg, ask, lot.shares)


class PhaseEngine(AdaptiveEngine):
    grid_type = PhaseGrid

    def __init__(self, *args, design, prior=(), **kwargs):
        self.policy = POLICIES[design]
        self.setting = self.policy.setting
        self.prior = prior
        super().__init__(*args, key=BASE, **kwargs)

    def allocation(self, leg):
        return (
            self.setting.core
            if leg == "core"
            else self.setting.weights[int(leg[1:]) - 1]
        )
