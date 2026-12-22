"""Pinned narrow grid comparison. Keep bar matching and account mechanics unchanged."""

from dataclasses import dataclass
from datetime import time
from statistics import fmean
from .adaptive import Adaptive, AdaptiveEngine, sell_limit
from .ladders import down, up

EQUAL = (1 / 3,) * 3
DEEP = (0.25, 0.35, 0.40)
SHALLOW = DEEP[::-1]
HIGH_FIRST = (0.02, 0.015, 0.01)
HIGH_LAST = HIGH_FIRST[::-1]
BASE = "small_adj"


@dataclass(frozen=True)
class Setting:
    title: str
    lookback: int = 20
    rate: float = 0.0035
    targets: tuple = (0.01,) * 3
    weights: tuple = EQUAL
    adjust: bool = True
    aged: str = ""
    core: float = 0

    def __post_init__(self):
        if (
            len(self.targets) != 3
            or len(self.weights) not in (0, 3)
            or sum(self.weights) + self.core > 1 + 1e-10
        ):
            raise ValueError("Bad allocations")


DESIGNS = {
    BASE: Setting("上轮窄档"),
    "ma15": Setting("买入中枢 MA15", lookback=15),
    "ma25": Setting("买入中枢 MA25", lookback=25),
    "gap30": Setting("间距 0.30%", rate=0.003),
    "gap40": Setting("间距 0.40%", rate=0.004),
    "exit75": Setting("卖价下限 0.75%", targets=(0.0075,) * 3),
    "exit125": Setting("卖价下限 1.25%", targets=(0.0125,) * 3),
    "raw": Setting("卖价不扣息", adjust=False),
    "high_first": Setting("浅档卖价较高", targets=HIGH_FIRST),
    "high_last": Setting("深档卖价较高", targets=HIGH_LAST),
    "deep": Setting("深档较重", weights=DEEP),
    "shallow": Setting("浅档较重", weights=SHALLOW),
    "both_first": Setting("浅档较重、卖价较高", weights=SHALLOW, targets=HIGH_FIRST),
    "both_last": Setting("深档较重、卖价较高", weights=DEEP, targets=HIGH_LAST),
    "cost": Setting("60 日后只保成本", aged="cost"),
    "release": Setting("60 日后取消下限", aged="release"),
    "core": Setting("20% 底仓加三档", weights=(0.8 / 3,) * 3, core=0.2),
    "passive20": Setting("只持两成底仓", weights=(), core=0.2),
    "hold": Setting("全额预算持有", weights=(), core=1),
}
PASSIVE = {"hold", "passive20"}


def exit_price(rule, i, box, entry, dividend, age):
    accrued = dividend if rule.adjust else 0
    if age >= 60 and rule.aged:
        return max(up(box), up(entry - accrued)) if rule.aged == "cost" else up(box)
    return sell_limit(box, entry, rule.targets[i - 1], accrued)


class DecadeGrid(Adaptive):
    def on_init(self):
        super().on_init()
        self.rule = self.strategy_engine.setting
        self.session_no = 0
        self.opened = {}
        for bar, close in self.strategy_engine.prior:
            self.atr.push(bar)
            if close is not None:
                self.history.append(close)

    def on_bars(self, bars):
        if bars[self.vt].datetime.time() == time(10):
            self.session_no += 1
        super().on_bars(bars)

    def on_trade(self, trade):
        super().on_trade(trade)
        k = self.orders[trade.vt_orderid].reference
        if k in self.lots:
            self.opened[k] = self.session_no
        else:
            self.opened.pop(k)

    def quote(self, atr, mark, event):
        self.cancel_all()
        e = self.strategy_engine
        p = self.rule
        if event == "first":
            if len(self.history) < p.lookback:
                raise ValueError("insufficient warmup")
            self.center = min(self.mid, fmean(list(self.history)[-p.lookback :]))
            self.mark10 = mark
        equity = self.get_cash_available() + mark * self.get_pos(self.vt)
        if p.core and "core" not in self.lots:
            e.bid("core", min(e.session.upper, down(self.mark10 * 1.02)), equity)
        step = max(0.01, atr / 2, self.mid * p.rate)
        for i in range(len(p.weights), 0, -1):
            k = f"r{i}"
            lot = self.lots.get(k)
            if lot is None:
                e.bid(k, down(self.center - i * step), equity)
            elif lot.day < e.day:
                ask = exit_price(
                    p,
                    i,
                    self.mid + (4 - i) * step,
                    lot.entry,
                    self.accrued[k],
                    self.session_no - self.opened[k],
                )
                e.ask(k, ask, lot.shares)


class DecadeEngine(AdaptiveEngine):
    grid_type = DecadeGrid

    def __init__(self, *args, design, prior=(), **kwargs):
        self.setting = DESIGNS[design]
        self.prior = prior
        super().__init__(*args, key=BASE, **kwargs)

    def allocation(self, leg):
        return (
            self.setting.core
            if leg == "core"
            else self.setting.weights[int(leg[1:]) - 1]
        )
