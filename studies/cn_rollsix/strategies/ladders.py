"""Preselected grid policies. Only the quote creation and budget weights vary."""

from collections import deque
from dataclasses import dataclass
from datetime import time
from math import ceil, floor
from statistics import fmean

from .engine import StockEngine
from .rollsix import RollSix


@dataclass(frozen=True)
class Plan:
    label: str
    description: str
    weights: tuple = (1 / 3,) * 3
    core: float = 0.0
    step: float = 0.5
    unit: str = "atr"
    exit_scale: float = 1.0
    min_gain: float = 0.0
    trend: bool = False
    rolling: bool = False


PLANS = {
    "original": Plan("原 Roll Six", "原脚本持仓数量分支，两档各半", (0.5, 0.5)),
    "paired": Plan("两档按编号", "各半，按买入档位匹配卖单", (0.5, 0.5)),
    "three": Plan("三档等权", "每档三分之一，每步 0.5 ATR"),
    "four": Plan("四档等权", "每档四分之一，每步 0.5 ATR", (0.25,) * 4),
    "heavy": Plan("三档递增", "从浅到深 20%、30%、50%", (0.2, 0.3, 0.5)),
    "wide": Plan("三档加宽", "每步 1 ATR", step=1),
    "cash": Plan("每档两分", "以两分为步长的三档", step=0.02, unit="yuan"),
    "percent": Plan(
        "每档 0.5%", "三档，每步为当天中枢的 0.5%", step=0.005, unit="ratio"
    ),
    "quick": Plan("卖距减半", "买价同三档等权，卖价距中枢减半", exit_scale=0.5),
    "floor": Plan(
        "卖价下限 1%", "三档卖价取箱体档位和买入价上浮 1% 的较高值", min_gain=0.01
    ),
    "trend": Plan("均线过滤", "10 点价格不低于前 20 日均线才挂买单，三档", trend=True),
    "core": Plan(
        "底仓加两档", "三分之一底仓，其余两档各三分之一", (1 / 3,) * 2, core=1 / 3
    ),
    "rolling": Plan(
        "成交移档",
        "基准随成交价移动，上下 1%，最多三份",
        step=0.01,
        unit="ratio",
        rolling=True,
    ),
    "hold33": Plan("只持底仓", "三分之一初始预算持有到期", (), core=1 / 3),
    "hold": Plan("全额预算持有", "初始预算全部用于单次限价买入，持有到期", (), core=1),
}
CONTROLS = ("hold33", "hold")


def down(p):
    return floor(round(100 * p, 9)) / 100


def up(p):
    return ceil(round(100 * p, 9)) / 100


def prices(plan, mid, atr, index, entry=None):
    """index is 1-based from the shallowest pullback."""
    step = plan.step * {"atr": atr, "yuan": 1, "ratio": mid}[plan.unit]
    bid = down(mid - index * step)
    ask = up(mid + (len(plan.weights) + 1 - index) * step * plan.exit_scale)
    if entry is not None and plan.min_gain:
        ask = max(ask, up(entry * (1 + plan.min_gain)))
    return bid, ask


class Ladder(RollSix):
    def on_init(self):
        super().on_init()
        self.plan = self.strategy_engine.plan
        self.closes = deque(maxlen=20)
        self.anchor = None

    def on_bars(self, bars):
        super().on_bars(bars)
        if bars[self.vt].datetime.time() == time(15):
            self.closes.append(self.strategy_engine.session.close)

    def quote(self, atr, mark, event):
        self.cancel_all()
        e = self.strategy_engine
        p = self.plan
        if event == "first":
            if p.trend and len(self.closes) != 20:
                raise ValueError("Daily warmup too short")
            self.allowed = not p.trend or mark >= fmean(self.closes)
            if not self.lots or self.anchor is None:
                self.anchor = self.mid
        equity = self.get_cash_available() + mark * self.get_pos(self.vt)
        if p.core and "core" not in self.lots:
            e.bid("core", min(e.session.upper, down(mark * 1.02)), equity)
        if p.rolling:
            self.roll(equity)
            return
        for i in range(len(p.weights), 0, -1):
            leg = f"r{i}"
            lot = self.lots.get(leg)
            bid, ask = prices(p, self.mid, atr, i, lot.entry if lot else None)
            if lot is None:
                if self.allowed:
                    e.bid(leg, bid, equity)
            elif lot.day < e.day:
                e.ask(leg, ask, lot.shares)

    def roll(self, equity):
        e = self.strategy_engine
        for i in range(1, len(self.plan.weights) + 1):
            leg = f"r{i}"
            if leg not in self.lots:
                e.bid(leg, down(self.anchor * (1 - self.plan.step)), equity)
                break
        for leg, lot in reversed(self.lots.items()):
            if lot.day < e.day:
                e.ask(leg, up(self.anchor * (1 + self.plan.step)), lot.shares)
                break

    def on_trade(self, trade):
        super().on_trade(trade)
        if self.plan.rolling:
            self.anchor = trade.price

    def after_fills(self, sold, mark):
        # The moving grid alone cancels and re-quotes even after a purchase.
        # Keep the same 14:00-open cancellation rule in every grid.
        super().after_fills(sold or self.plan.rolling, mark)


class LadderEngine(StockEngine):
    strategy_type = Ladder

    def __init__(self, *args, plan, **kwargs):
        self.plan = plan
        super().__init__(*args, **kwargs)

    def allocation(self, leg):
        if leg == "core":
            return self.plan.core
        return self.plan.weights[int(leg[1:]) - 1]
