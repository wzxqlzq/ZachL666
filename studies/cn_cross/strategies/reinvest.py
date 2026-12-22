"""Keep a simultaneous Turtle exit clock per filled purchase, even after sale."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from math import fsum
from vnpy_research.portfolio import Account, Entitlements
from vnpy_research.execution import Simulator
from vnpy_research.engine import Result
from vnpy_research.strategies import Context, Turtle
from studies.cn_cross.strategies.exit import TenPercent

START = date(2019, 4, 8)
END = date(2020, 3, 27)


@dataclass
class Clock:
    symbol: str
    buy: date
    stop: float
    units: int
    signal: date | None = None
    release: date | None = None
    exit: date | None = None
    net: float = 0.0
    held: float = 0.0
    locked_until: date | None = None
    why: str = ""

    def adjust(self, action):
        assert action.rights == 0
        self.stop = round(self.stop * action.multiplier, 10)
        extra = int(
            self.units * (Decimal(str(action.bonus)) + Decimal(str(action.transfer)))
        )
        if extra:
            self.units += extra
            self.locked_until = action.listing

    def open(self, day, can_trade):
        if (
            self.signal
            and can_trade
            and day > self.signal
            and (not self.locked_until or day >= self.locked_until)
        ):
            self.release = day
            return True
        return False

    def close(self, day, price, completed):
        if self.signal is None:
            if price <= self.stop:
                self.signal, self.why = day, "fixed_stop"
            elif price < min(b.low_price for b in completed[-20:]):
                self.signal, self.why = day, "breakdown"

    def sell(self, day, net, mode):
        assert self.exit is None
        self.exit, self.net = day, net
        if not self.release and (mode == "hold" or (mode == "local" and day > START)):
            self.held = net


class Replay:
    """One-session daily PIT replay using public accounting, execution and signals."""

    def __init__(self, config, h, schedule, case, mode, events):
        self.h = h
        (self.market,) = config.markets
        self.schedule = schedule
        self.case = case
        self.mode = mode
        self.ac = Account(self.market.initial_cash)
        self.book = Entitlements(self.ac, h.actions)
        self.broker = Simulator(self.market, self.ac)
        self.model = (
            Turtle(config.strategy)
            if case in "AC"
            else TenPercent(config.strategy, events)
        )
        self.ended = set()
        self.pool = set()
        self.clocks = {}
        self.active = {}
        self.log = []
        self.signals = []

    def step(self, day, allbars, past):
        h, ac, b = self.h, self.ac, self.broker
        (slot,) = h.sessions[day]
        now = slot.start
        if day in self.schedule:
            self.pool = set(self.schedule[day].symbols) - self.ended
            b.cancel_unselected(self.pool, now)
        ac.pay_dividends(day, h.dividends)
        ac.distribute(day, h.liquidations.get(day, {}))
        self.book.open(day)
        removals = h.terminals.get(day, set())
        assert not removals.intersection(ac.positions)
        self.ended.update(removals)
        self.pool.difference_update(removals)
        for s in removals & b.pending.keys():
            _, o = b.pending.pop(s)
            o.status, o.reason, o.time = "CANCELLED", "terminal", now
        ac.settle(now, h.settlements.get(day, {}), self.market.terminal_policy)
        for action in h.actions.get(day, []):
            b.adjust(action)
            for clock in self.active.values():
                if clock.symbol == action.symbol:
                    clock.adjust(action)
        released = 0
        for key, clock in list(self.active.items()):
            assert clock.symbol not in removals
            if clock.open(day, clock.symbol in allbars):
                released += clock.held
                del self.active[key]
        symbols = sorted((self.pool | ac.positions.keys()) - self.ended)
        bars = {s: allbars[s] for s in symbols if s in allbars}
        sells = {
            s: (s, pos.entry_time.date())
            for s, pos in ac.positions.items()
            if s in b.pending
        }
        n = len(ac.trades)
        b.on_open(now, {s: bar.open_price for s, bar in bars.items() if s in sells})
        frozen = 0
        for tr in ac.trades[n:]:
            key = sells[tr["symbol"]]
            c = self.clocks[key]
            c.sell(day, tr["shares"] * tr["exit_price"] * 0.9995, self.mode)
            frozen += c.held
        locked = fsum(c.held for c in self.active.values())
        assert locked <= ac.cash + 1e-5
        ac.cash = max(0.0, ac.cash - locked)
        b.on_open(now, {s: bar.open_price for s, bar in bars.items() if s not in sells})
        ac.cash += locked
        for s, pos in ac.positions.items():
            if pos.entry_time == now:
                key = (s, day)
                assert key not in self.clocks
                self.clocks[key] = self.active[key] = Clock(
                    s, day, pos.stop, pos.shares
                )
        for c in self.active.values():
            if c.symbol in allbars:
                c.close(day, allbars[c.symbol].close_price, past[c.symbol])
        ac.marks.update({s: bar.close_price for s, bar in bars.items()})
        ac.record(slot.end, set(bars))
        ac.curve[-1]["close_only"] = ""
        eq = ac.equity
        self.log.append(
            dict(
                day=day,
                locked=locked,
                frozen=frozen,
                released=released,
                available=ac.cash - locked,
                equity=eq,
            )
        )
        for s, bar in bars.items():
            pos = ac.positions.get(s)
            if s in b.pending or not pos and s not in self.pool:
                continue
            ctx = Context(
                bar,
                slot.end,
                past[s],
                eq,
                self.market.lots[s],
                pos.shares if pos else 0,
                pos.stop if pos else 0,
            )
            sig = self.model.on_bar(ctx)
            if sig:
                self.signals.append(sig)
                b.submit(sig)
        self.book.close(day)

    def finish(self):
        self.broker.finish()
        ac = self.ac
        ac.trades.extend(pos.trade(ac.marks[s]) for s, pos in ac.positions.items())
        assert len(ac.trades) == len(self.clocks)
        if self.case in "AC":
            assert all(c.exit == c.release for c in self.clocks.values())
        return Result(self.market, ac, self.signals, self.broker.orders)
