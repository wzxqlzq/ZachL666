"""Track the cash left after each purchase and isolate its effect."""

from dataclasses import dataclass

from .shares import ShareGrid, ShareEngine, Policy, PLANS
from .ladders import down


@dataclass(frozen=True)
class Extra(Policy):
    sweep: str = ""
    spike: bool = False


EXTRA = {
    "drip": PLANS["drip"],
    "seed_cash": Extra("只补首日余额", sweep="initial"),
    "sweep": Extra("复投＋次日补买", sweep="all"),
    "sweep5": Extra("低吸 5 日＋补买", dip=5, sweep="all"),
    "retain1": Extra("留零头 · 当日", True, 0.01, 1),
    "retain5": Extra("留零头 · 5 日", True, 0.01, 5),
    "retain20": Extra("留零头 · 20 日", True, 0.01, 20),
    "retain_filter": Extra("留零头 · 5 日避涨", True, 0.01, 5, True),
    "wick": Extra("冲高回落 · 5 日", True, 0.01, 5, spike=True),
    "wick_cash": Extra("冲高回落＋补买", True, 0.01, 5, spike=True, sweep="all"),
}


def reversal(high, close, prior, atr):
    return high >= prior * 1.01 - 1e-9 and high - close >= max(0.01, atr / 2) - 1e-9


class ExtraGrid(ShareGrid):
    def quote(self, atr, mark, event):
        e = self.strategy_engine
        if getattr(e.plan, "spike", False):
            bar = e.bars[self.vt]
            e.sell_today = reversal(bar.high_price, mark, self.history[-1], atr)
        super().quote(atr, mark, event)
        if e.sweep_day and e.sweep_day < e.day:
            e.sweep_day = None
            if not e.dividend:
                e.buy_cash(
                    "divExtra" + e.day,
                    min(e.session.upper, down(mark * 1.02)),
                    e.unassigned(),
                    "sweep",
                )


class ExtraEngine(ShareEngine):
    grid_type = ExtraGrid

    def __init__(self, *args, design, **kwargs):
        super().__init__(*args, design="drip", **kwargs)
        self.design = design
        self.plan = EXTRA[design]
        self.retain = self.plan.split
        self.spare = {}
        self.sweep_day = None
        self.sell_today = True

    def ask(self, leg, price, n):
        if self.auction or self.sell_today:
            super().ask(leg, price, n)

    def execute(self, order, price):
        super().execute(order, price)
        f = self.fills[-1]
        k = f["leg"]
        if f["side"] == "SELL":
            lot = self.wallets[k]
            lot["money"] = round(lot["money"] + self.spare.pop(k, 0), 6)
        else:
            why = self.reasons[f["order"]]
            if why in ("discount", "deadline", "auction"):
                self.spare[k] = self.rounds[-1]["cash"]
            if (
                not self.auction
                and getattr(self.plan, "sweep", "")
                and (why == "initial" or why == "payout" and self.plan.sweep == "all")
            ):
                self.sweep_day = self.day
        if self.unassigned() < -1e-5:
            raise ValueError("Reserve mismatch")

    def unassigned(self):
        return round(super().unassigned() - sum(self.spare.values()), 6)
