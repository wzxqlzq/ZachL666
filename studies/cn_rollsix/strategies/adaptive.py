"""Adaptive Roll Six. Prices are unadjusted. Only known dividends change quotes."""

from collections import deque
from dataclasses import dataclass
from datetime import time
from itertools import product
from random import Random
from statistics import fmean
from .engine import StockEngine
from .rollsix import RollSix
from .ladders import Ladder, PLANS, down, up


@dataclass(frozen=True)
class Rule:
    label: str
    gap: str = "atr"
    rotation: bool = False
    target: float = 0
    adjust: bool = False
    core_only: bool = False


GAPS = {"atr": "1 ATR", "dynamic": "动态档距", "stretch": "高位拉宽"}
RULES = {k: Rule(PLANS[k].label) for k in ("original", "floor", "hold")}
RULES["signal"] = Rule("只做动态底仓", rotation=True, core_only=True)
RULES["half_adj"] = Rule("半 ATR · 扣息 1%", "half", False, 0.01, True)
for gap, rot in product(GAPS, (False, True)):
    choices = [
        ("plain", "不设下限", 0, False),
        ("fixed", "原成本 1%", 0.01, False),
        ("adj", "扣息 1%", 0.01, True),
    ]
    if gap != "atr":
        choices.extend(
            [("low", "扣息 0.5%", 0.005, True), ("high", "扣息 2%", 0.02, True)]
        )
    for tag, label, margin, adjust in choices:
        key = gap + ("_rot" if rot else "") + "_" + tag
        RULES[key] = Rule(
            GAPS[gap] + ("＋动态底仓" if rot else "") + " · " + label,
            gap,
            rot,
            margin,
            adjust,
        )
PREVIOUS = {
    "original": "original",
    "floor": "floor",
    "hold": "hold",
    "atr_plain": "wide",
}
PASSIVE = {"hold", "signal"}
PRIMARY = tuple(RULES)
EXTRAS = {
    "bid": "仅买入拉宽",
    "cap": "买入中枢封顶",
    "ma15": "拉宽 MA15",
    "ma25": "拉宽 MA25",
}
for gap, label in EXTRAS.items():
    for tag, name, margin in [
        ("plain", "不设下限", 0),
        ("adj", "扣息 1%", 0.01),
        ("high", "扣息 2%", 0.02),
    ]:
        RULES[gap + "_" + tag] = Rule(
            label + " · " + name, gap, False, margin, bool(margin)
        )
EXTRA = tuple(x for x in RULES if x not in PRIMARY)


NARROW = {"small": 0.0035, "medium": 0.005}
DENSE = []
for gap, rate in NARROW.items():
    for tag, name, margin in [
        ("plain", "不设下限", 0),
        ("adj", "扣息 1%", 0.01),
        ("high", "扣息 2%", 0.02),
    ]:
        code = gap + "_" + tag
        DENSE.append(code)
        RULES[code] = Rule(
            f"中枢封顶 · 窄档 {rate:.2%} · " + name, gap, False, margin, bool(margin)
        )


def band(mid, atr, avg, gap):
    if gap == "half":
        return atr / 2
    if gap == "atr":
        return atr
    return max(atr, mid * 0.005, 0.02, mid - avg if gap == "stretch" else 0)


def levels_for_day(mid, atr, avg, gap):
    if gap in NARROW:
        h = max(0.01, atr / 2, mid * NARROW[gap])
        return min(mid, avg), h, h
    if gap in ("bid", "ma15", "ma25"):
        buy = band(mid, atr, avg, "stretch")
        return mid, buy, band(mid, atr, avg, "dynamic") if gap == "bid" else buy
    step = band(mid, atr, avg, gap)
    return min(mid, avg) if gap == "cap" else mid, step, step


def regime(closes, prior):
    if len(closes) != 30:
        raise ValueError("30 completed sessions required")
    ratio = round(fmean(closes[-10:]) / fmean(closes), 12)
    return True if ratio >= 1.01 else False if ratio <= 0.99 else prior


def sell_limit(ask, entry, target, dividends):
    return max(up(ask), up(entry * (1 + target) - dividends)) if target else up(ask)


class Adaptive(RollSix):
    def on_init(self):
        super().on_init()
        self.rule = RULES[self.strategy_engine.key]
        self.history = deque(maxlen=30)
        self.in_trend = False
        self.accrued = {}

    def on_bars(self, bars):
        e = self.strategy_engine
        stamp = bars[self.vt].datetime.time()
        if stamp == time(10):
            div = e.session.dividend
            if div:
                self.history = deque(
                    (round(x - div, 8) for x in self.history), maxlen=30
                )
                for leg in self.lots:
                    self.accrued[leg] = round(self.accrued[leg] + div, 8)
        super().on_bars(bars)
        if stamp == time(15):
            self.history.append(e.session.close)

    def on_trade(self, trade):
        leg = self.orders[trade.vt_orderid].reference
        super().on_trade(trade)
        if leg in self.lots:
            self.accrued[leg] = 0.0
        else:
            self.accrued.pop(leg)

    def quote(self, atr, mark, event):
        e = self.strategy_engine
        p = self.rule
        self.cancel_all()
        if event == "first":
            history = list(self.history)
            self.in_trend = p.rotation and regime(history, self.in_trend)
            lookback = {"ma15": 15, "ma25": 25}.get(p.gap, 20)
            self.avg = fmean(history[-lookback:])
            self.mark10 = mark
        assert not ("core" in self.lots and "r3" in self.lots)
        equity = self.get_cash_available() + mark * self.get_pos(self.vt)
        core = self.lots.get("core")
        if self.in_trend and core is None and "r3" not in self.lots:
            e.bid("core", min(e.session.upper, down(self.mark10 * 1.02)), equity)
        if not self.in_trend and core and core.day < e.day:
            e.ask("core", max(e.session.lower, up(self.mark10 * 0.98)), core.shares)
        if p.core_only:
            return
        center, step, exit_step = levels_for_day(self.mid, atr, self.avg, p.gap)
        for i in (3, 2, 1):
            leg = f"r{i}"
            lot = self.lots.get(leg)
            if lot is None:
                if i != 3 or not (self.in_trend or core):
                    e.bid(leg, down(center - i * step), equity)
            elif lot.day < e.day:
                div = self.accrued[leg] if p.adjust else 0
                px = sell_limit(
                    self.mid + (4 - i) * exit_step, lot.entry, p.target, div
                )
                e.ask(leg, px, lot.shares)


class AdaptiveEngine(StockEngine):
    grid_type = Adaptive

    def __init__(self, *args, key, seed=None, **kwargs):
        self.key = key
        if key == "original":
            self.strategy_type = RollSix
        elif key in ("hold", "floor"):
            self.strategy_type = Ladder
            self.plan = PLANS[key]
        else:
            self.strategy_type = self.grid_type
        super().__init__(*args, **kwargs)
        if self.case == "mix":
            if seed is None:
                raise ValueError("Mixed replay needs an order seed")
            self.coin = Random(seed)
            self.penetration = None

    def allocation(self, leg):
        if self.key == "original":
            return 0.5
        return 1 if self.key == "hold" else 1 / 3

    def submit(self, leg, buy, price, n, target, reserve):
        super().submit(leg, buy, price, n, target, reserve)
        if self.case == "mix":
            self.tickets[next(reversed(self.tickets))]["required_fen"] = (
                self.coin.getrandbits(1)
            )
