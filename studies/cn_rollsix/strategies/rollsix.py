"""ZachL Roll Six. Signals use completed 30m bars or the path up to a fill."""

from dataclasses import dataclass
from datetime import time
from math import ceil, floor

from vnpy.alpha import AlphaStrategy
from vnpy.trader.constant import Direction
from vnpy.trader.object import BarData, TradeData


@dataclass(frozen=True)
class Lot:
    day: str
    shares: int
    entry: float


class WilderATR:
    """Pine ta.atr: first true range is H-L, seed with an SMA, then use RMA."""

    def __init__(self, length):
        self.length = length
        self.last = None
        self.atr = None
        self.total = 0.0
        self.n = 0

    def preview(self, high, low):
        prev = self.last if self.last is not None else low
        tr = max(high, prev) - min(low, prev)
        if self.atr is None:
            return (
                (self.total + tr) / self.length if self.n + 1 == self.length else None
            )
        return self.atr + (tr - self.atr) / self.length

    def push(self, bar):
        return self.update(bar.high_price, bar.low_price, bar.close_price)

    def update(self, high, low, close):
        self.atr = self.preview(high, low)
        prev = self.last if self.last is not None else low
        self.total += max(high, prev) - min(low, prev)
        self.n += 1
        self.last = close
        return self.atr


def levels(mid, width, step):
    """One tuple per Pine entry ID: buy and corresponding exit, in CNY."""

    def bid(k):
        return floor(round((mid - k * width) * 100, 9)) / 100

    def ask(k):
        return ceil(round((mid + k * width) * 100, 9)) / 100

    if width <= 0 or not 0 < step < 1:
        raise ValueError("Invalid grid spacing")
    return {"avg_buy": (bid(step), ask(1)), "l_buy": (bid(1), ask(step))}


class RollSix(AlphaStrategy):
    atr_n = 14
    daily_atr = False
    atr_parameter = 1.0
    atr_offset = 0.0
    step = 0.5

    def on_init(self):
        (self.vt,) = self.vt_symbols
        self.atr = WilderATR(self.atr_n if self.daily_atr else 6 * self.atr_n)
        self.lots: dict[str, Lot] = {}
        self.boxes = []

    def on_bars(self, bars: dict[str, BarData]):
        bar = bars[self.vt]
        engine = self.strategy_engine
        if self.daily_atr:
            if bar.datetime.time() == time(15):
                s = engine.session
                self.atr.update(s.high, s.low, s.close)
            atr = self.atr.atr
        else:
            atr = self.atr.push(bar)
        if engine.auction or not engine.live:
            return
        if bar.datetime.time() == time(10):
            if atr is None:
                raise ValueError("Provide enough pre-start bars to seed ATR")
            self.mid = (bar.high_price + bar.low_price) / 2
            self.quote(atr, bar.close_price, "first")
        elif bar.datetime.time() >= time(14, 30):
            self.cancel_all()

    def quote(self, atr, mark, event):
        self.cancel_all()
        engine = self.strategy_engine
        book = levels(self.mid, atr * self.atr_parameter + self.atr_offset, self.step)
        self.boxes.append(
            dict(
                stamp=engine.datetime,
                tick=engine.tick,
                reason=event,
                mid=self.mid,
                atr=atr,
                al=book["avg_buy"][0],
                l=book["l_buy"][0],
                ah=book["l_buy"][1],
                h=book["avg_buy"][1],
                before="|".join(sorted(self.lots)),
            )
        )
        equity = self.get_cash_available() + mark * self.get_pos(self.vt)
        # Pine's one-position branch ALWAYS buys L and exits avg_buy. When
        # only l_buy remains, the exit has no matching entry. Use distinct
        # internal keys for two l_buy lots sharing the same Pine entry ID.
        count = len(self.lots)
        if not count:
            engine.bid("l_buy", book["l_buy"][0], equity)
            engine.bid("avg_buy", book["avg_buy"][0], equity)
            return
        if count == 1:
            if engine.case == "by_id" and "l_buy" in self.lots:
                engine.bid("avg_buy", book["avg_buy"][0], equity)
            else:
                key = "l_buy#2" if "l_buy" in self.lots else "l_buy"
                engine.bid(key, book["l_buy"][0], equity)
        for leg, lot in self.lots.items():
            entry_id = leg.split("#")[0]
            if count == 1 and engine.case != "by_id" and entry_id != "avg_buy":
                continue
            if lot.day < engine.day:
                engine.ask(leg, book[entry_id][1], lot.shares)

    def on_trade(self, trade: TradeData):
        e = self.strategy_engine
        leg = self.orders[trade.vt_orderid].reference
        if trade.direction == Direction.LONG:
            if leg in self.lots:
                raise ValueError("Duplicate leg")
            self.lots[leg] = Lot(e.day, int(trade.volume), trade.price)
        else:
            lot = self.lots.pop(leg)
            if lot.day >= e.day or lot.shares != trade.volume:
                raise ValueError("Invalid T+1 exit")

    def after_fills(self, sold, mark):
        """Recalculate once per execution price, including a simultaneous -2."""
        e = self.strategy_engine
        # Pine hour refers to the opening time of the 30-minute candle.
        if e.bar_end.time() >= time(14, 30):
            self.cancel_all()
        elif sold:
            atr = (
                self.atr.atr
                if self.daily_atr
                else self.atr.preview(e.seen_high, e.seen_low)
            )
            self.quote(atr, mark, "sell")
