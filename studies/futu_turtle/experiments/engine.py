"""Offline shim for the unchanged Futu editor copy. No broker or live imports."""

from collections import defaultdict
from datetime import timedelta
from types import SimpleNamespace as NS
import math, statistics, hashlib
from .market import SYMS, SOURCE, rows, save
from .fees import fees


def noop(*args, **kwargs):
    return None


def stats(daily, curve, initial):
    ret = [b / a - 1 for a, b in zip([initial] + daily[:-1], daily)]
    peak = initial
    dd = 0.0
    for v in curve:
        peak = max(v, peak)
        dd = min(dd, v / peak - 1)
    return dict(
        end=daily[-1],
        total=daily[-1] / initial - 1,
        annual=(daily[-1] / initial) ** (252 / len(daily)) - 1,
        mdd=dd,
        sharpe=statistics.mean(ret) / statistics.stdev(ret) * math.sqrt(252)
        if statistics.stdev(ret)
        else None,
    )


class Replay:
    def __init__(self, data, config, out):
        self.data = data
        self.cfg = NS(**config)
        self.out = out
        self.out.mkdir()
        self.cash = self.start = self.cfg.capital
        self.positions = dict.fromkeys(SYMS, 0)
        self.marks = dict.fromkeys(SYMS, 0.0)
        self.monthly = defaultdict(int)
        self.cashflow = defaultdict(float)
        self.divs = defaultdict(float)
        self.orders = []
        self.blocks = []
        self.curve = []
        self.daily = []
        self.trades = []
        self.live = {}
        self.interest = 0.0
        self.income = []
        self.now = next(iter(data.sessions.values()))[0].start
        self.current = {}
        self.prev = {}
        self.context = {}
        self.benchmark = self.cfg.name == "equal"
        if not self.benchmark:
            self.attach()

    def attach(self):
        it = iter(SYMS)
        enums = "FLOAT INT BOOL US HK USD HKD ET CCT SECURITY D1 H1 CLOSE NONE LONG SHORT BUY SELL DAY MKT RTH".split()
        enum = NS(**{k: k for k in enums})
        env = {
            k: enum
            for k in "AlgoStrategyType GlobalType Market TimeZone Currency BarType DataType PositionSide OrderSide TimeInForce OrdType TSType USMktStatus".split()
        }
        env.update(
            StrategyBase=object,
            APIException=type("APIException", (Exception,), {}),
            print=noop,
            declare_strategy_type=noop,
            declare_trig_symbol=lambda: next(it),
            show_variable=lambda v, k: v,
            get_symbol_code=str,
            Contract=str,
            get_symbol_market=lambda s: s.split(".")[0],
            device_time=lambda zone: self.now,
            USmarket_status=lambda s: "RTH",
            bar_high=lambda s, tf, i: self.bar(s, tf, i, True),
            bar_low=lambda s, tf, i: self.bar(s, tf, i, False),
            atr_atr=lambda s, n, tf, i: self.atr(s, n, i),
            ema=lambda s, n, tf, field, i: self.ema(s, n, i),
            is_ema_bullish_alignment=noop,
            is_ema_bearish_alignment=noop,
            position_holding_qty=self.positions.get,
            position_side=lambda s: "LONG" if self.positions[s] > 0 else "NONE",
            net_asset=lambda currency: self.equity(),
            max_qty_to_buy_on_margin=self.capacity,
            max_qty_to_sell=self.positions.get,
            place_market=self.place,
        )
        code = SOURCE.read_bytes()
        assert (
            hashlib.sha256(code).hexdigest()
            == "96ff96a003793c7d77d75a080c9e67be9a3ac3524e0dd5e7d18ad59dc585ede3"
        )
        exec(compile(code, str(SOURCE), "exec"), env)
        self.strat = env["Strategy"]()
        self.strat.initialize()
        # Flat start. Apply the measured live setting before the first callback.
        assert not any(self.positions.values()) and self.strat.pyramid_input == 0.5
        assert self.cfg.pyramid_atr in (0.5, 1.0)
        self.strat.pyramid_input = self.cfg.pyramid_atr
        args = {k: v for k, v in vars(self.strat).items() if k.endswith("_input")}
        assert (
            args["enter_input"],
            args["exit_input"],
            args["stop_input"],
            args["pyramid_input"],
            args["lever_input"],
            args["max_symbol_units_input"],
            args["max_market_units_input"],
        ) == (20, 10, 2, self.cfg.pyramid_atr, 1, 4, 10)
        assert (
            not args["need_short_input"]
            and not args["ema_alignment_input"]
            and args["need_long_input"]
        )
        save(self.out / "strategy_parameters.json", args)

    def atr(self, s, n, i):
        assert n == 14
        if i == 1:
            return None  # init_data warm-up probe
        assert i == 2
        return self.context[s].atr

    def ema(self, s, n, i):
        assert n == 89 and i == 2
        return self.context[s].ema

    def bar(self, s, tf, i, high):
        if tf == "D1":
            if i == 500:
                return None
            assert 2 <= i <= 21
            ctx = self.context[s]
            return (ctx.high if high else ctx.low)[i - 2]
        assert tf == "H1" and i == 2
        if s not in self.prev or s not in self.current:
            # No signal or fill for this asset. Neither exit nor entry can trigger.
            return -math.inf if high else math.inf
        bar = self.prev[s]
        return bar.h if high else bar.l

    def equity(self):
        return self.cash + sum(self.positions[s] * self.marks[s] for s in SYMS)

    def quote(self, s, n, side):
        b = self.current[s]
        sign = 1 if side == "BUY" else -1
        p = b.o * (1 + sign * self.cfg.slip / 10000)
        fee = fees(
            self.now.date(),
            n,
            p * n,
            side,
            self.cfg.plan,
            self.monthly[self.now.strftime("%Y%m")],
        )
        return p, fee

    def capacity(self, s, **kwargs):
        # Strategy asks whether the whole (unrounded) planned unit fits.
        qty = self.strat.symbols[s]["par"]
        n = math.floor(qty)
        eq = self.equity()
        if n < 1:
            reason = "less_than_one"
        else:
            p, charge = self.quote(s, n, "BUY")
            new_equity = eq - n * (p - self.marks[s]) - sum(charge.values())
            if eq - self.cash + n * self.marks[s] <= self.cfg.limit * new_equity:
                return qty
            reason = "buying_power"
        self.blocks.append(
            dict(
                time=self.now,
                symbol=s,
                requested=qty,
                cash=self.cash,
                equity=eq,
                reason=reason,
            )
        )
        return 0

    def place(self, s, qty, side, tif):
        buy = side == "BUY"
        n = math.floor(qty)
        assert n > 0 and (buy or n == self.positions[s]) and tif == "DAY"
        if not self.benchmark:
            assert self.signal_time < self.now and s in self.prev and s in self.current
            assert self.signal_time.date() == self.now.date()
            ctx = self.strat.symbols[s]
            line = ctx["next"] if self.positions[s] else ctx["long_enter"]
            hi = self.prev[s].h
            lo = self.prev[s].l
            if buy:
                assert hi > line and hi > self.context[s].ema
                if self.positions[s]:
                    assert lo >= max(ctx["stop"], ctx["long_exit"])
                else:
                    assert lo > line - 2 * ctx["atr"]
                assert abs(qty - self.equity() * 0.01 / (2 * ctx["atr"])) < 1e-6
                reason = "add" if self.positions[s] else "enter"
            else:
                assert lo < max(ctx["stop"], ctx["long_exit"])
                reason = "stop" if lo < ctx["stop"] else "channel"
            info = dict(
                source_start=self.signal_time,
                source_end=self.signal_time + timedelta(hours=1),
                high=hi,
                low=lo,
                entry=ctx["long_enter"],
                exit=ctx["long_exit"],
                atr=ctx["atr"],
                ema=self.context[s].ema,
                stop_before=ctx["stop"],
                next_before=ctx["next"],
                units_before=ctx["buy_count"],
                market_before=self.strat.total_long,
            )
            assert info["source_end"] <= self.now
        else:
            reason = "equal"
            info = {}
        p, charge = self.quote(s, n, side)
        cost = sum(charge.values())
        change = (-1 if buy else 1) * p * n - cost
        before = self.equity()
        if buy and not self.positions[s]:
            self.live[s] = dict(
                symbol=s, opened=self.now, qty=0, layers=0, invested=0.0, dividends=0.0
            )
        pos = self.live[s]
        if buy:
            pos["qty"] += n
            pos["invested"] -= change
            pos["layers"] += 1
        else:
            assert n == pos["qty"]
            self.finish(s, change, "closed")
        self.cash += change
        self.cashflow[s] += change
        self.positions[s] += n if buy else -n
        self.monthly[self.now.strftime("%Y%m")] += n
        self.orders.append(
            dict(
                time=self.now,
                symbol=s,
                side=side,
                reason=reason,
                requested=qty,
                qty=n,
                raw=self.current[s].o,
                fill=p,
                slippage=abs(p - self.current[s].o) * n,
                **charge,
                fees=cost,
                cash_change=change,
                before=before,
                cash=self.cash,
                **info,
            )
        )
        if buy:
            assert self.equity() - self.cash <= self.cfg.limit * self.equity() + 1e-5
        return len(self.orders)

    def finish(self, s, proceeds, status):
        pos = self.live.pop(s)
        pnl = proceeds - pos["invested"] + pos["dividends"]
        self.trades.append(
            dict(
                **pos,
                asof=self.now,
                status=status,
                proceeds_or_mark=proceeds,
                pnl=pnl,
                ret=pnl / pos["invested"],
                days=(self.now.date() - pos["opened"].date()).days,
            )
        )

    def step(self, d, slots, idx):
        slot = slots[idx]
        self.now = slot.start
        self.current = {
            s: self.data.hours[s][slot.start]
            for s in SYMS
            if slot.start in self.data.hours[s]
        }
        self.marks.update({s: b.o for s, b in self.current.items()})
        if self.benchmark:
            if not self.orders:
                assert len(self.current) == 4
                for s in SYMS:
                    budget = self.start / 4
                    n = math.floor(budget / self.current[s].o)
                    while n:
                        p, cost = self.quote(s, n, "BUY")
                        if n * p + sum(cost.values()) <= budget:
                            break
                        n -= 1
                    self.place(s, n, "BUY", "DAY")
        else:
            # Skip the opening callback as in the Futu source. Never use the prior session's last bar.
            self.prev = {}
            if idx:
                back = 2 if self.cfg.delay and idx >= 2 else 1
                self.signal_time = slots[idx - back].start
                self.prev = {
                    s: self.data.hours[s][self.signal_time]
                    for s in SYMS
                    if self.signal_time in self.data.hours[s]
                }
            count = len(self.orders)
            self.strat.handle_data()
            if idx == 0:
                assert len(self.orders) == count
            assert 0 <= self.strat.total_long <= 10
            for s in SYMS:
                state = self.strat.symbols[s]
                assert state["buy_count"] == self.live.get(s, {}).get("layers", 0) <= 4
                assert state["prepared_day"] == d.day
                assert state["price_basis_day"] == d.isoformat()
        self.marks.update({s: b.c for s, b in self.current.items()})
        if idx == len(slots) - 1:
            self.marks = {s: self.data.daily[s][d].c for s in SYMS}
        self.now = slot.end
        val = self.equity()
        assert val > 0 and min(self.positions.values()) >= 0
        self.curve.append(
            dict(
                time=self.now,
                equity=val,
                cash=self.cash,
                exposure=1 - self.cash / val,
                layers=sum(x["layers"] for x in self.live.values()),
                stale="|".join(
                    s for s in SYMS if s not in self.current and self.positions[s]
                ),
                **{s[3:]: q for s, q in self.positions.items()},
            )
        )

    def run(self):
        prev = None
        for day, slots in self.data.sessions.items():
            if prev and getattr(self.cfg, "usd_monthly", False):
                from .margin import accrue

                accrue(self, prev, day)
            elif prev and self.cash < 0:
                cost = -self.cash * self.cfg.interest * (day - prev).days / 365
                self.interest += cost
                self.cash -= cost
                self.income.append(
                    dict(date=day, symbol="USD", amount=-cost, reason="interest")
                )
            for s in SYMS:
                if self.positions[s] and day in self.data.div[s]:
                    amount = self.data.div[s][day] * self.positions[s]
                    self.cash += amount
                    self.live[s]["dividends"] += amount
                    self.divs[s] += amount
                    self.income.append(
                        dict(date=day, symbol=s, amount=amount, reason="gross_dividend")
                    )
                today = self.data.features[day, s]
                if self.cfg.lag_daily and prev:
                    # In live observations the once-daily channel/ATR can be stale even with a fresh EMA.
                    stale = self.data.features[prev, s]
                    self.context[s] = NS(
                        high=stale.high, low=stale.low, atr=stale.atr, ema=today.ema
                    )
                else:
                    self.context[s] = today
            for idx in range(len(slots)):
                self.step(day, slots, idx)
            self.daily.append(
                dict(
                    date=day,
                    equity=self.equity(),
                    cash=self.cash,
                    exposure=1 - self.cash / self.equity(),
                )
            )
            prev = day
        for s in list(self.live):
            self.finish(s, self.positions[s] * self.marks[s], "open")
        closed = [a for a in self.trades if a["status"] == "closed"]
        metrics = stats(
            [a["equity"] for a in self.daily],
            [a["equity"] for a in self.curve],
            self.start,
        )
        breakdown = []
        for s in SYMS:
            pnl = self.cashflow[s] + self.divs[s] + self.positions[s] * self.marks[s]
            assert (
                abs(pnl - sum(a["pnl"] for a in self.trades if a["symbol"] == s)) < 1e-5
            )
            orders = [o for o in self.orders if o["symbol"] == s]
            breakdown.append(
                dict(
                    symbol=s,
                    pnl=pnl,
                    return_contribution=pnl / self.start,
                    dividends=self.divs[s],
                    fills=len(orders),
                    fees=sum(x["fees"] for x in orders),
                    end_qty=self.positions[s],
                )
            )
        assert (
            abs(
                self.equity()
                - self.start
                - sum(x["pnl"] for x in breakdown)
                + self.interest
            )
            < 1e-5
        )
        result = dict(
            **vars(self.cfg),
            **metrics,
            fills=len(self.orders),
            closed=len(closed),
            open=len(self.trades) - len(closed),
            win_rate=sum(t["pnl"] > 0 for t in closed) / len(closed)
            if closed
            else None,
            fees=sum(o["fees"] for o in self.orders),
            slippage=sum(o["slippage"] for o in self.orders),
            financing=self.interest,
            dividends=sum(self.divs.values()),
            capacity_skips=len(self.blocks),
            avg_exposure=statistics.mean(x["exposure"] for x in self.curve),
            peak_exposure=max(x["exposure"] for x in self.curve),
            max_layers=max(x["layers"] for x in self.curve),
        )
        for name, table in [
            ("trades", self.trades),
            ("orders", self.orders),
            ("equity_curve", self.curve),
            ("daily", self.daily),
            ("blocked", self.blocks),
            ("income", self.income),
            ("attribution", breakdown),
        ]:
            rows(self.out / (name + ".csv"), table)
        save(self.out / "summary.json", result)
        return result, self.daily
