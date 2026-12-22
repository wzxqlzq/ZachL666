"""Run original Turtle accounts, then the same engine with a separate add queue."""

import json
from dataclasses import replace
from datetime import date
from math import floor
from types import FunctionType
from settings import ROOT, SRC, OUT, specs, plan, read, write, digest, context
from vnpy_research.engine import replay_steps
from market import test, asof
from vnpy_research.execution import Simulator
from vnpy_research.random_control import lockstep
from vnpy_research.breadth import project
from vnpy_research.strategies import Turtle
from vnpy_research.analytics import summarize
from vnpy_research.reporting import export_market


def bound(fn, **kw):
    return FunctionType(
        fn.__code__,
        dict(fn.__globals__, **kw),
        fn.__name__,
        fn.__defaults__,
        fn.__closure__,
    )


attempts = []
opportunities = []
firsts = []
frozen = {
    v: h
    for h, v in [
        s.split(maxsplit=1) for s in (SRC / "015.sha256").read_text().splitlines()
    ]
}
assert (
    digest(ROOT / "plan.json")
    == (ROOT / "registered.txt").read_text().splitlines()[1].split()[0]
)
hashes = {}
for path in [ROOT / "plan.json", *sorted(SRC.rglob("*"))]:
    if path.is_file():
        n = str(path.relative_to(ROOT))
        hashes[n] = digest(path)
        if n not in ("plan.json", "input/015.sha256", "input/industry.csv"):
            assert (
                hashes[n]
                == frozen["output/summary.csv" if n == "input/summary015.csv" else n]
            )
(OUT / "inputs.json").write_text(json.dumps(hashes, indent=2))
assert all(
    hashes[f] == v for f, v in json.loads((ROOT / "snapshot.json").read_text()).items()
)
print("Inputs verified")
m, cfg, h, cal = context()
assert m.initial_cash == 1e7 and cfg.risk_per_trade == 0.01
assert m.execution.commission_bps == m.execution.slippage_bps == 5
print("PIT and CN_10 verified")


def lot(q):
    return floor(q / 100) * 100


def limits(arm, e, n, p, cash, first_cap, initial):
    if not p:
        return dict(
            previous_equity=e,
            atr_pct="",
            risk_qty="",
            fund_qty="",
            cash_qty="",
            first_request=first_cap,
            requested="",
            binding="",
        )
    risk = lot(0.005 * e / (2 * n))
    money = lot(0.05 * e / p)
    cap = (
        first_cap
        if arm == "C"
        else min(risk, money, first_cap if initial else float("inf"))
    )
    binding = (
        "legacy"
        if arm == "C"
        else "signal"
        if initial and first_cap < min(risk, money)
        else "risk"
        if 0.005 * e / (2 * n) <= 0.05 * e / p
        else "capital"
    )
    return dict(
        previous_equity=e,
        atr_pct=100 * n / p,
        risk_qty=risk,
        fund_qty=money,
        cash_qty=lot(cash / (1.0005 * p)),
        first_request=first_cap,
        requested=cap,
        binding=binding,
    )


class Ladder(Simulator):
    def __init__(self, config, account, key, arm):
        super().__init__(config, account)
        self.key = key
        self.arm = arm
        self.active = {}
        self.queue = {}
        self.pool = set()
        self.fund = "finite"
        self.equity = 1e7

    def cancel_unselected(self, candidates, stamp):
        super().cancel_unselected(candidates, stamp)
        self.pool = set(candidates)

    def adjust(self, event):
        super().adjust(event)
        if event.symbol in self.active:
            self.active[event.symbol]["blocked"] = True

    def on_open(self, stamp, prices):
        d = str(stamp.date())
        # Execute sells before testing any new name. Preserve the original fill engine.
        ready = [
            pair
            for pair in self.pending.values()
            if pair[0].time <= stamp and pair[0].symbol in prices
        ]
        for sig, o in sorted(
            ready, key=lambda pair: (pair[0].side != "SELL", pair[0].symbol)
        ):
            symbol = sig.symbol
            if sig.side == "SELL":
                super().on_open(stamp, {symbol: prices[symbol]})
                if o.status == "FILLED":
                    del self.active[symbol]
        post_sales = self.account.cash
        for sig, o in sorted(ready, key=lambda pair: pair[0].symbol):
            if sig.side != "BUY":
                continue
            symbol = sig.symbol
            assert (
                self.config.lots[symbol] == 100
                and sig.requested == o.requested
                and symbol not in self.active
            )
            p = prices[symbol] * 1.0005
            before = self.account.cash
            sizes = limits(
                self.arm,
                self.equity,
                sig.stop_distance / 2,
                p,
                before,
                sig.requested,
                True,
            )
            check = test(d, symbol, self.account.positions)
            blocked = []
            if "I" in self.arm and check["industry_flag"]:
                blocked.append("industry")
            if "R" in self.arm and check["corr_flag"]:
                blocked.append("correlation")
            req = sizes["requested"]
            if blocked:
                del self.pending[symbol]
                o.status = "REJECTED"
                o.reason = "+".join(blocked)
                o.time = stamp
                o.open_price = prices[symbol]
            else:
                self.pending[symbol] = (replace(sig, requested=req), o)
                super().on_open(stamp, {symbol: prices[symbol]})
            assert o.filled == (0 if blocked else min(req, sizes["cash_qty"]))
            firsts.append(
                dict(
                    scheme=self.key + "_" + self.arm,
                    key=self.key,
                    arm=self.arm,
                    fund="finite",
                    symbol=symbol,
                    signal=str(sig.time.date()),
                    day=d,
                    n=sig.stop_distance / 2,
                    filled=o.filled,
                    op=o.open_price,
                    price=p,
                    commission=o.commission,
                    stop=o.stop if o.stop is not None else "",
                    reason=o.reason or "full",
                    before=before,
                    after=self.account.cash,
                    after_sales=post_sales,
                    **sizes,
                    **check,
                )
            )
            if o.filled:
                self.active[symbol] = dict(
                    entry=d,
                    n=sig.stop_distance / 2,
                    cap=sig.requested,
                    level=1,
                    last=p,
                    blocked=False,
                )
        after_new = self.account.cash
        for symbol, t in sorted(self.queue.items()):
            a = self.active[symbol]
            p = self.account.positions[symbol]
            assert a["entry"] == t["entry"] and a["level"] + 1 == t["level"]
            cash = self.account.cash
            op = prices.get(symbol, 0)
            price = op * 1.0005
            sizing = limits(self.arm, self.equity, a["n"], price, cash, a["cap"], False)
            t.update(sizing, asof=asof[d])
            stop = p.stop
            n = 0
            if a["blocked"]:
                why = "ex"
            elif symbol not in self.pool:
                why = "left_pool"
            elif op <= 0:
                why = "no_quote"
            elif price < a["last"]:
                why = "below_last"
            else:
                n = min(sizing["requested"], sizing["cash_qty"])
                why = (
                    "below_lot"
                    if not sizing["requested"]
                    else "full"
                    if n == sizing["requested"]
                    else "partial"
                    if n
                    else "cash"
                )
            fee = n * price * 0.0005
            if n:
                assert (
                    a["entry"] < d
                    and n % 100 == 0
                    and n <= sizing["requested"]
                    and p.entry_shares == p.shares
                )
                self.account.cash = max(0.0, cash - n * price - fee)
                p.entry_price = (p.entry_price * p.entry_shares + n * price) / (
                    p.entry_shares + n
                )
                p.entry_shares += n
                p.entry_fee += fee
                p.shares += n
                p.stop = max(stop, price - 2 * a["n"])
                a["last"] = price
                a["level"] += 1
            t.update(
                day=d,
                open_in=int(symbol in self.pool),
                op=op or "",
                price=price if op else "",
                filled=n,
                amount=n * price,
                commission=fee,
                old_stop=stop,
                stop=p.stop,
                after_sales=post_sales,
                after_new=after_new,
                before=cash,
                after=self.account.cash,
                reason=why,
                if_first=min(sizing["requested"], lot(post_sales / (price * 1.0005)))
                if price
                else "",
                if_first_add=min(sizing["requested"], lot(after_new / (price * 1.0005)))
                if price
                else "",
            )
        self.queue.clear()

    def close(self, day, bars):
        acct = self.account
        parts = sorted(
            [acct.marks[s] * v.shares for s, v in acct.positions.items()], reverse=True
        )
        gross = sum(parts)
        assert acct.equity > 0 and acct.cash >= 0
        self.equity = acct.equity
        for s, v in sorted(acct.positions.items()):
            weights.append(
                dict(
                    key=self.key,
                    arm=self.arm,
                    day=str(day),
                    symbol=s,
                    shares=v.shares,
                    market_value=acct.marks[s] * v.shares,
                )
            )
        breadth.append(
            dict(
                key=self.key,
                arm=self.arm,
                fund=self.fund,
                day=str(day),
                count=len(parts),
                effective=gross * gross / sum(x * x for x in parts) if gross else 0,
                top=parts[0] / gross if gross else 0,
                top3=sum(parts[:3]) / gross if gross else 0,
                top_nav=parts[0] / acct.equity if gross else 0,
            )
        )
        assert set(self.active) == set(self.account.positions)
        for s, a in sorted(self.active.items()):
            if a["level"] == 4:
                continue
            bar = bars.get(s)
            if bar is None or s in self.pending:
                continue
            close = bar.close_price
            line = a["last"] + 0.5 * a["n"]
            if close < line:
                continue
            reason = (
                "ex"
                if a["blocked"]
                else ("left_pool" if s not in self.pool else "sent")
            )
            t = dict(
                key=self.key,
                arm=self.arm,
                fund=self.fund,
                signal_in=int(s in self.pool),
                symbol=s,
                entry=a["entry"],
                level=a["level"] + 1,
                signal=str(day),
                close=close,
                last=a["last"],
                n=a["n"],
                line=line,
                scheme=self.key + "_" + self.arm,
            )
            opportunities.append(
                dict(
                    key=self.key,
                    arm=self.arm,
                    fund=self.fund,
                    symbol=s,
                    entry=a["entry"],
                    level=t["level"],
                    signal=t["signal"],
                    reason=reason,
                    in_pool=int(s in self.pool),
                    ex_block=int(a["blocked"]),
                )
            )
            if reason == "sent":
                self.queue[s] = t
                attempts.append(t)

    def finish(self):
        for row in self.queue.values():
            row.update(
                day="",
                asof="",
                previous_equity="",
                atr_pct="",
                risk_qty="",
                fund_qty="",
                cash_qty="",
                first_request="",
                requested="",
                binding="",
                open_in="",
                op="",
                price="",
                filled=0,
                amount=0,
                commission=0,
                old_stop="",
                stop="",
                after_sales="",
                after_new="",
                before="",
                after="",
                reason="expired",
                if_first="",
                if_first_add="",
            )
        super().finish()


weights = []
breadth = []
jobs = {}
routing = {}
for key in specs:
    weekly = read(SRC / "schedules" / (key + ".csv"))
    frozen_list = {
        date.fromisoformat(q["effective"]): tuple(q["symbols"].split(","))
        for q in weekly
    }
    for arm in plan["arms"]:
        table = project(cal, frozen_list, 10)
        assert len(table) == len(weekly) == 510
        for d, r in zip(sorted(table), weekly, strict=True):
            assert r["as_of"] == str(table[d].as_of) < str(d) == r["effective"]
            assert (
                tuple(table[d].symbols) == frozen_list[d]
                and len(set(frozen_list[d])) == 10
            )
            assert set(frozen_list[d]) <= set(m.eligible(d))
        for fund in plan["funds"]:
            sc = dict(table)
            jobs[key, arm, fund] = sc
            routing[id(sc)] = (key, arm, fund)


def route(market, settings, hist, model, schedule, past, bars):
    key, arm, fund = routing[id(schedule)]
    cfg = replace(settings, risk_per_trade=0.005)
    brokers = []

    def build(config, account):
        b = Ladder(config, account, key, arm)
        brokers.append(b)
        return b

    private = bound(
        replay_steps,
        Simulator=build,
    )
    gen = private(market, cfg, hist, Turtle(cfg), schedule, past, bars)
    while True:
        try:
            day = next(gen)
        except StopIteration as done:
            return done.value
        brokers[0].close(day, bars)
        yield day


# Avoid building bars for stocks that cannot ever be present in the fixed schedules.
needed = set().union(
    *(set(r.symbols) for table in jobs.values() for r in table.values())
)
h.daily = {s: v for s, v in h.daily.items() if s in needed}
h.actions = {
    dt: [v for v in actions if v.symbol in needed] for dt, actions in h.actions.items()
}
assert set(h.daily) == needed and len(needed) == 199
driver = bound(lockstep, replay_steps=route)
for arm in plan["arms"]:
    for fund in plan["funds"]:
        (OUT / fund / arm).mkdir(parents=True)
checks = []
for (key, arm, fund), result in zip(
    jobs, driver(m, cfg, h, list(jobs.values())), strict=True
):
    folder = OUT / fund / arm / key
    obs = summarize(result)
    if arm in plan["arms"]:
        sub = [
            r
            for r in attempts
            if r["key"] == key and r["arm"] == arm and r["fund"] == fund
        ]
        obs["fills"] += sum(r["filled"] > 0 for r in sub)
        obs["signals"] += len(sub)
        obs["rejected"] += sum(r["reason"] == "cash" for r in sub)
        obs["commission"] += sum(r["commission"] for r in sub)
    export_market(folder, result, obs)
    print(key, arm, fund, obs["final_equity"], obs["sharpe"], obs["max_drawdown_pct"])
    if arm == "C" and fund == "finite":
        for q in sorted(folder.glob("*.csv")):
            sha = digest(q)
            assert sha == frozen[f"output/finite/{arm}/{key}/{q.name}"], q
            checks.append(
                dict(key=key, arm=arm, file=q.name, sha256=sha, rows=len(read(q)))
            )
assert len(checks) == 10
write("breadth.csv", breadth)
write("holdings.csv", weights)
write("ledger_check.csv", checks)
write("first.csv", firsts)
write("add_orders.csv", attempts)

write("eligibility.csv", opportunities)
print(
    "015 C identical, first orders, add attempts, adds",
    len(firsts),
    len(attempts),
    sum(bool(r["filled"]) for r in attempts),
)
