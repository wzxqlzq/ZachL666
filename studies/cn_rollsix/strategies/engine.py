"""Single-stock extension of vn.py Alpha's bar loop and limit order book."""

from datetime import time
from math import floor

import polars as pl
from vnpy.alpha import BacktestingEngine
from vnpy.trader.constant import Direction, Interval, Status
from vnpy.trader.object import TradeData

from .rollsix import RollSix


def ticks(bar):
    """TV-style OHLC path in fen. On equal distances visit the low first."""
    o, h, low, c = (
        round(p * 100)
        for p in (bar.open_price, bar.high_price, bar.low_price, bar.close_price)
    )
    yield o
    p = o
    first, second = (h, low) if h - o < o - low else (low, h)
    for q in (first, second, c):
        step = 1 if q > p else -1
        yield from range(p + step, q + step, step)
        p = q


def auction_cap(case, session):
    if case == "auction":
        return session.upper
    if case == "guard02":
        return min(session.upper, (round(session.ref * 100) * 102 // 100) / 100)
    raise ValueError(case)


class StockEngine(BacktestingEngine):
    """Reuse Alpha order submission, cancellation, callbacks and gross daily PnL.

    The generic matcher uses the preceding bar as the daily limit reference,
    has no settlement lots and cannot rematch after a fill inside a bar.
    """

    strategy_type = RollSix

    def __init__(
        self,
        lab,
        args,
        rules,
        bars,
        sessions,
        case,
        sub=None,
        signals=None,
        scenario=None,
    ):
        super().__init__(lab)
        self.vt = args.symbol
        self.rules, self.sessions, self.case = rules, sessions, case
        self.auction = case in ("auction", "guard02")
        self.scenario = scenario or case
        self.pine = self.scenario == "commission_only"
        self.zero_slip_commission = getattr(args, "zero_slip_commission", None)
        self.penetration = int(case == "through")
        self.sub, self.signals = sub, signals
        self.start_day = args.start
        self.set_parameters(
            [self.vt],
            Interval.MINUTE,
            bars[0].datetime,
            bars[-1].datetime,
            capital=args.capital,
            annual_days=252,
        )
        self.add_strategy(
            self.strategy_type,
            dict(
                atr_n=args.atr_n,
                daily_atr=args.daily_atr,
                atr_parameter=args.atr_parameter,
                atr_offset=args.atr_offset,
                step=args.step,
            ),
            pl.DataFrame(),
        )
        self.history_data = {(b.datetime, self.vt): b for b in bars}
        self.dts = {b.datetime for b in bars}
        self.ledger = []
        self.fills = []
        self.tickets = {}
        self.tick = 0
        self.last_nav = self.capital
        self.day = None

    def fee(self, side, n, px):
        if self.pine:
            return dict(
                commission=round(n * px * 0.0005, 6),
                stamp_tax=0,
                transfer=0,
                slippage=0,
            )
        terms = {}
        if self.zero_slip_commission is not None:
            terms = dict(commission=self.zero_slip_commission, minimum=5.0)
        parts = self.rules.costs(self.vt, self.day, side, n, px, **terms)
        parts.pop("total")
        parts["stamp_tax"] = parts.pop("stamp")
        parts["slippage"] = (
            0 if self.scenario == "no_slip" or terms else round(n * px * 0.0005, 6)
        )
        return parts

    def allocation(self, leg):
        return 0.5

    def bid(self, leg, price, equity):
        if not self.session.lower <= price <= self.session.upper:
            return
        # Never spend unfilled sales or use a future opening price for sizing.
        available = self.cash - sum(
            self.tickets[k]["reserve"] for k in self.active_limit_orders
        )
        target = floor(equity * self.allocation(leg) / price / 100) * 100
        n = min(target, floor(max(available, 0) / price / 100) * 100)
        while n:
            required = round(price * n + sum(self.fee("BUY", n, price).values()), 6)
            if required <= available + 1e-7:
                self.submit(leg, True, price, n, target, required)
                break
            n -= 100

    def ask(self, leg, price, n):
        if self.session.lower <= price <= self.session.upper:
            self.submit(leg, False, price, n, n, 0)

    def submit(self, leg, buy, price, n, target, reserve):
        if (
            n > self.rules.max_qty(self.vt, self.day)
            or self.rules.buy_lots(self.vt, n) != n
        ):
            raise ValueError("Unsupported lot size or order splitting required")
        send = self.strategy.buy if buy else self.strategy.sell
        (oid,) = send(self.vt, price, n)
        self.limit_orders[oid].reference = leg
        self.tickets[oid] = dict(
            order=oid,
            stamp=self.datetime,
            tick=self.tick,
            leg=leg,
            side="BUY" if buy else "SELL",
            limit=price,
            target=target,
            shares=n,
            reserve=reserve,
            status="working",
            ended=None,
            end_tick=None,
        )

    def finish(self, oid, status):
        self.tickets[oid].update(status=status, ended=self.datetime, end_tick=self.tick)

    def cancel_order(self, strategy, vt_orderid):
        if vt_orderid in self.active_limit_orders:
            self.finish(vt_orderid, "cancelled")
        super().cancel_order(strategy, vt_orderid)

    def execute(self, order, price):
        oid = order.vt_orderid
        buy = order.direction == Direction.LONG
        leg = order.reference
        if not buy and self.strategy.lots[leg].day >= self.day:
            raise ValueError("Attempted to sell locked shares")
        self.active_limit_orders.pop(oid)
        order.traded = order.volume
        order.status = Status.ALLTRADED
        self.finish(oid, "filled")
        self.strategy.update_order(order)
        self.trade_count += 1
        trade = TradeData(
            gateway_name=self.gateway_name,
            symbol=order.symbol,
            exchange=order.exchange,
            orderid=order.orderid,
            tradeid=str(self.trade_count),
            direction=order.direction,
            offset=order.offset,
            price=price,
            volume=order.volume,
            datetime=self.datetime,
        )
        side = "BUY" if buy else "SELL"
        fees = self.fee(side, order.volume, price)
        value = price * order.volume
        self.cash = round(
            self.cash + (-value if buy else value) - sum(fees.values()), 6
        )
        if self.cash < 0:
            raise ArithmeticError("Negative cash")
        self.trades[trade.vt_tradeid] = trade
        self.strategy.update_trade(trade)
        self.fills.append(
            dict(
                day=self.day,
                stamp=self.datetime,
                tick=self.tick,
                order=oid,
                side=side,
                leg=leg,
                limit=order.price,
                price=price,
                shares=order.volume,
                **fees,
                cash=self.cash,
                position=self.strategy.get_pos(self.vt),
            )
        )

    def pre_open(self):
        entries, exits = self.signals.get(self.day, ((), ()))
        for leg in entries:
            if leg not in self.strategy.lots:
                self.bid(leg, auction_cap(self.case, self.session), self.last_nav)
        for leg in exits:
            if leg in self.strategy.lots:
                self.ask(leg, self.session.lower, self.strategy.lots[leg].shares)

    def match_open(self, bar):
        self.datetime = self.bar_end.replace(hour=9, minute=30)
        self.tick += 1
        op = bar.open_price
        for order in list(self.active_limit_orders.values()):
            buy = order.direction == Direction.LONG
            if bar.volume <= 0:
                why = "no_quote"
            elif buy and op >= self.session.upper:
                why = "up_limit"
            elif not buy and op <= self.session.lower:
                why = "down_limit"
            elif buy and op > order.price:
                why = "above_bid"
            else:
                self.execute(order, op)
                continue
            self.strategy.cancel_order(order.vt_orderid)
            self.finish(order.vt_orderid, why)

    def match_path(self, bar):
        self.seen_low = self.seen_high = bar.open_price
        for chunk in self.sub[self.bar_end] if self.sub else [bar]:
            self.datetime = chunk.datetime
            if not chunk.volume:
                continue
            for vertex, px in enumerate(ticks(chunk)):
                self.tick += 1
                mark = px / 100
                self.seen_low = min(self.seen_low, mark)
                self.seen_high = max(self.seen_high, mark)
                # Complete simultaneously marketable orders before repricing.
                # Replacement orders first become actionable at the next tick.
                filled = sold = False
                for order in list(self.active_limit_orders.values()):
                    buy = order.direction == Direction.LONG
                    bound = round(order.price * 100)
                    required = self.penetration
                    if required is None:
                        required = self.tickets[order.vt_orderid]["required_fen"]
                    reached = px <= bound - required if buy else px >= bound + required
                    if reached and (
                        mark < self.session.upper if buy else mark > self.session.lower
                    ):
                        self.execute(order, mark if vertex == 0 else order.price)
                        filled = True
                        sold |= not buy
                if filled:
                    self.strategy.after_fills(sold, mark)

    def cross_order(self):
        bar = self.bars[self.vt]
        if self.auction and self.bar_end.time() == time(10):
            self.match_open(bar)
        elif not self.auction and self.active_limit_orders:
            self.match_path(bar)
        self.datetime = self.bar_end

    def new_bars(self, dt):
        self.bar_end = dt
        self.tick += 1
        self.day = dt.date().isoformat()
        self.live = self.day >= self.start_day
        self.session = self.sessions[self.day]
        if dt.time() == time(10):
            if self.active_limit_orders:
                raise ValueError("Overnight order")
            self.datetime = dt.replace(hour=9, minute=15)
            self.dividend = (
                0
                if self.pine
                else round(self.strategy.get_pos(self.vt) * self.session.dividend, 2)
            )
            self.cash = round(self.cash + self.dividend, 6)
            if self.auction and self.live:
                self.pre_open()
        super().new_bars(dt)
        if dt.time() == time(15):
            close = self.session.close
            self.daily_results[dt.date()].update_close_prices({self.vt: close})
            pos = self.strategy.get_pos(self.vt)
            if self.active_limit_orders or pos != sum(
                lot.shares for lot in self.strategy.lots.values()
            ):
                raise ValueError("Position or resting order mismatch")
            self.last_nav = round(self.cash + pos * close, 6)
            if self.live:
                self.ledger.append(
                    dict(
                        day=self.day,
                        cash=self.cash,
                        shares=pos,
                        close=close,
                        dividend=self.dividend,
                        nav=self.last_nav,
                        legs="|".join(sorted(self.strategy.lots)),
                    )
                )

    def run_backtesting(self):
        # The stock Alpha loop catches exceptions and silently returns partial runs.
        self.strategy.on_init()
        for dt in sorted(self.dts):
            self.new_bars(dt)
        if not self.ledger:
            raise ValueError("Empty evaluation window")
