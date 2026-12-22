"""Run original Turtle accounts, then the same engine with a separate add queue."""

import json
from dataclasses import replace
from datetime import date
from math import floor
from types import FunctionType
from settings import ROOT, SRC, OUT, specs, plan, read, write, digest, context
from vnpy_research.engine import replay_steps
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
        s.split(maxsplit=1) for s in (SRC / "012.sha256").read_text().splitlines()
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
        if n not in ("plan.json", "input/012.sha256"):
            assert (
                hashes[n]
                == frozen["output/summary.csv" if n == "input/summary012.csv" else n]
            )
(OUT / "inputs.json").write_text(json.dumps(hashes, indent=2))
print("Inputs verified")
m, cfg, h, cal = context()
assert m.initial_cash == 1e7 and cfg.risk_per_trade == 0.01
assert m.execution.commission_bps == m.execution.slippage_bps == 5
print("PIT and CN_10 verified")


def lots(cash, price, cap):
    return min(cap, floor(cash / (price * 1.0005) / 100) * 100)


class Ladder(Simulator):
    def __init__(self, config, account, key, arm):
        super().__init__(config, account)
        self.key = key
        self.arm = arm
        self.active = {}
        self.queue = {}
        self.pool = set()
        self.ex_today = set()

    def cancel_unselected(self, candidates, stamp):
        super().cancel_unselected(candidates, stamp)
        self.pool = set(candidates)

    def adjust(self, event):
        super().adjust(event)
        if event.symbol in self.active:
            self.active[event.symbol]["blocked"] = True

    def on_open(self, stamp, prices):
        d = str(stamp.date())
        executable = [
            (s, o)
            for s, o in self.pending.values()
            if s.time <= stamp and s.symbol in prices
        ]
        before = self.account.cash
        super().on_open(stamp, prices)
        post_sales = before
        for s, o in sorted(executable, key=lambda pair: pair[0].symbol):
            symbol = s.symbol
            if s.side == "SELL":
                if o.status == "FILLED":
                    post_sales += o.filled * o.fill_price - o.commission
                    del self.active[symbol]
                continue
            assert self.config.lots[symbol] == 100 and s.requested == o.requested
            assert o.status in ("FILLED", "REJECTED")
            firsts.append(
                dict(
                    key=self.key,
                    arm=self.arm,
                    symbol=symbol,
                    signal=str(s.time.date()),
                    day=d,
                    n=s.stop_distance / 2,
                    requested=o.requested,
                    filled=o.filled,
                    op=o.open_price,
                    price=o.fill_price or 0,
                    commission=o.commission,
                    stop=o.stop if o.stop is not None else "",
                    reason=o.reason or "full",
                )
            )
            if o.filled:
                assert symbol not in self.active
                self.active[symbol] = dict(
                    entry=d,
                    n=s.stop_distance / 2,
                    cap=o.requested,
                    level=1,
                    last=o.fill_price,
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
                n = lots(cash, price, a["cap"])
                why = "full" if n == a["cap"] else ("partial" if n else "cash")
            fee = n * price * 0.0005
            if n:
                assert (
                    a["entry"] < d
                    and n % 100 == 0
                    and n <= a["cap"]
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
                if_first=lots(post_sales, price, a["cap"])
                if op and why in ("cash", "full", "partial")
                else "",
                if_first_add=lots(after_new, price, a["cap"])
                if op and why in ("cash", "full", "partial")
                else "",
            )
        self.queue.clear()

    def close(self, day, bars):
        if self.arm != "C":
            return
        assert set(self.active) == set(self.account.positions)
        for s, a in sorted(self.active.items()):
            if a["level"] == 4:
                continue
            bar = bars.get(s)
            if bar is None or s in self.pending:
                continue
            close = bar.close_price
            line = a["last"] + plan["groups"]["C"]["interval"] * a["n"]
            if close < line:
                continue
            reason = (
                "ex"
                if a["blocked"]
                else ("left_pool" if s not in self.pool else "sent")
            )
            t = dict(
                key=self.key,
                symbol=s,
                entry=a["entry"],
                level=a["level"] + 1,
                signal=str(day),
                close=close,
                last=a["last"],
                n=a["n"],
                line=line,
                requested=a["cap"],
            )
            opportunities.append(
                dict(
                    **t,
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


jobs = {}
routing = {}
for key in specs:
    weekly = read(SRC / "schedules" / (key + ".csv"))
    frozen_list = {
        date.fromisoformat(q["effective"]): tuple(q["symbols"].split(","))
        for q in weekly
    }
    for arm in plan["groups"]:
        table = project(cal, frozen_list, 10)
        assert len(table) == len(weekly) == 510
        for d, r in zip(sorted(table), weekly, strict=True):
            assert r["as_of"] == str(table[d].as_of) < str(d) == r["effective"]
            assert (
                tuple(table[d].symbols) == frozen_list[d]
                and len(set(frozen_list[d])) == 10
            )
            assert set(frozen_list[d]) <= set(m.eligible(d))
        jobs[key, arm] = table
        routing[id(table)] = (key, arm)


def route(market, settings, hist, model, schedule, past, bars):
    key, arm = routing[id(schedule)]
    cfg = replace(settings, risk_per_trade=plan["groups"][arm]["risk"])
    brokers = []

    def build(config, account):
        b = Ladder(config, account, key, arm)
        brokers.append(b)
        return b

    private = bound(replay_steps, Simulator=build)
    gen = private(market, cfg, hist, Turtle(cfg), schedule, past, bars)
    while True:
        try:
            day = next(gen)
        except StopIteration as done:
            return done.value
        brokers[0].close(day, bars)
        yield day


driver = bound(lockstep, replay_steps=route)
for arm in plan["groups"]:
    (OUT / arm).mkdir()
checks = []
for (key, arm), result in zip(
    jobs, driver(m, cfg, h, list(jobs.values())), strict=True
):
    folder = OUT / arm / key
    obs = summarize(result)
    if arm == "C":
        sub = [r for r in attempts if r["key"] == key]
        obs["fills"] += sum(r["filled"] > 0 for r in sub)
        obs["signals"] += len(sub)
        obs["rejected"] += sum(r["reason"] == "cash" for r in sub)
        obs["commission"] += sum(r["commission"] for r in sub)
    export_market(folder, result, obs)
    print(key, arm, obs["final_equity"], obs["sharpe"], obs["max_drawdown_pct"])
    if arm == "A":
        for q in sorted(folder.glob("*.csv")):
            sha = digest(q)
            assert sha == frozen[f"output/code/{key}/{q.name}"], q
            checks.append(dict(key=key, file=q.name, sha256=sha, rows=len(read(q))))
assert len(checks) == 10
write("ledger_check.csv", checks)
write("first.csv", firsts)
write("add_orders.csv", attempts)
write("adds.csv", [r for r in attempts if r["filled"]])
write("eligibility.csv", opportunities)
print(
    "A identical, first orders, add attempts, adds",
    len(firsts),
    len(attempts),
    sum(bool(r["filled"]) for r in attempts),
)
