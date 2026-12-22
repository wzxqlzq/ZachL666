"""Frozen strategy comparisons and one-factor changes, replayed in CN pairs."""

from math import fsum
from functools import partial
import json
from studies.manage import digest
from studies.cn_cross.experiments.drawdown import read
from .terminal_ledger import audit
from .paired import (
    KEYS,
    config,
    executions,
    prepare,
    policy,
    REFS,
    Recorder,
    compare_old,
    write,
    write_json,
)
from .book import (
    distance,
    buy_lots,
    base_ticket,
    buy_price,
    affordable,
    required,
    AShareBook,
)
from . import selection_check, exit_check, size_check

GROUPS = (
    (selection_check, ("pool_r4", "pool_tw8")),
    (exit_check, ("trail11", "trail13")),
    (size_check, ("risk08", "risk12")),
)
VARIANTS = ("main", *(x for _, group in GROUPS for x in group))


class PairedBook(AShareBook):
    """Vary ATR risk without changing the historical fixed-risk implementation."""

    def __init__(self, *args, risk=0.01, schedule=None):
        super().__init__(*args)
        self.schedule = schedule or {}
        self.frozen = {}
        self.conversions = []
        if risk not in (0.008, 0.01, 0.012) or self.exec.hindsight:
            raise ValueError("unsupported risk or execution")
        self.p = dict(self.p, risks=[risk])

    def settle(self, d, day):
        # Same dividend/ATR roll as front.Book, with terminal positions locked.

        a = self.account
        before = {
            e.symbol: (a.positions[e.symbol].shares, a.positions[e.symbol].dividends)
            for e in self.market.actions.get(d, [])
            if e.symbol in self.trades
        }
        self.actions.open(d)
        for e in self.market.actions.get(d, []):
            s = e.symbol
            if s in self.buys:
                sig, capital, n = self.buys[s]
                self.buys[s] = sig, capital, n * e.multiplier
            if s in before:
                assert not e.rights
                pos = a.positions[s]
                qty, div = before[s]
                self.trades[s].update(
                    e.multiplier, pos.shares - qty, round((pos.dividends - div) * 100)
                )

        for s in self.market.terminals.get(d, set()):
            self.buys.pop(s, None)
            self.sells.pop(s, None)
            if s in self.trades:
                assert s in self.schedule[day]
                self.frozen[s] = self.schedule[day][s]
        for s in self.frozen:
            self.pending.pop(s, None)
            assert (
                s not in self.buys
                and s not in self.sells
                and not self.v.px[s][self.i, 4]
            )

    def cash_claims(self, day):
        # All orders have already been sized. No reuse of proceeds in this auction.
        for s, t in list(self.frozen.items()):
            if day < t["settlement"]:
                continue
            assert day == t["settlement"]
            a = self.account
            price = float(t["recovery"] or 0)
            qty = a.positions[s].shares
            old = a.marks[s]
            self.conversions.append(
                dict(
                    symbol=s,
                    entry=self.trades[s].entry,
                    end_exclusive=t["end_exclusive"],
                    settlement=day,
                    kind=t["terminal_type"],
                    qty=qty,
                    mark=old,
                    price=price,
                    cash=qty * price,
                    change=qty * (price - old),
                )
            )
            a.cash += qty * price
            a.marks[s] = price
            self.close_trade(s, day)
            del a.positions[s], a.marks[s], self.trades[s], self.frozen[s]

    def buys_before_open(self, day, marks, quotes=None):
        if quotes is not None:
            raise ValueError("unexpected quote access")
        cash = self.account.cash
        used = fsum(distance(t, marks[s]) for s, t in self.trades.items())
        heat = max(0.0, self.prev * self.p["budget"] - used)
        result = []
        for s in sorted(list(self.buys)):
            if s not in self.pool[self.i]:
                del self.buys[s]
                continue
            sig, initial, n = self.buys[s]
            info = self.terms.get(s, self.i)
            if not info or info.st:
                result.append(
                    base_ticket(
                        s,
                        day,
                        "BUY",
                        sig,
                        "no_reference" if not info else "risk_warning",
                        info,
                        0,
                        0,
                    )
                )
                continue
            limit = buy_price(info, self.exec.guard)
            calc = limit
            base = min(initial, self.prev)
            funds = base * self.p["caps"][0]
            if self.p["gap"] is not None:
                funds = min(
                    funds, self.prev * (self.line(s, self.i - 1) - self.p["gap"])
                )
            target = buy_lots(s, min(funds / calc, base * self.p["risks"][0] / (2 * n)))
            nmax = target
            if self.p["budget"]:
                nmax = min(nmax, buy_lots(s, heat / (2 * n)))
            q = affordable(s, day, nmax, cash, calc, self.exec.slip)
            reserve = required(s, day, q, calc, self.exec.slip)
            assert reserve <= cash + 1e-6 and q <= nmax
            kind = "cash" if q < nmax else "budget" if nmax < target else "entry"
            ticket = base_ticket(s, day, "BUY", sig, kind, info, q, limit)
            ticket.update(atr=n, reserved=reserve, risk=2 * n * q, target=target)
            result.append(ticket)
            cash -= reserve
            heat = max(0.0, heat - ticket["risk"])
        self.cash_claims(day)
        return result, used


def parameters(k, variant):
    if variant not in VARIANTS:
        raise ValueError("unknown scenario")
    p = policy(k)
    p["trail"] = {"trail11": 0.11, "trail13": 0.13}.get(variant, p["trail"])
    pool = REFS[{"pool_r4": "D", "pool_tw8": "F"}.get(variant, "B")]
    risk = {"risk08": 0.008, "risk12": 0.012}.get(variant, p["risks"][0])
    return p, pool, risk


def terminal_schedule(args, h):
    assert (
        json.loads((args.root / "design.json").read_bytes())["config"]["markets"]["CN"][
            "terminal_policy"
        ]
        == "zero"
    )
    securities = args.data / "CN_securities.csv"
    assert (
        digest(securities)
        == "77d45275b39345fb911f112e6275cf864682a93a6658c00ba6ad80044ff91dd5"
    )
    schedule = {}
    for t in read(securities):
        day = t["end_exclusive"]
        if not day:
            continue
        if t["terminal_type"] == "conversion_open_proxy":
            assert day < t["settlement"] and float(t["recovery"]) == float(
                t["ratio"]
            ) * float(t["successor_open"])
        else:
            assert (
                t["terminal_type"] == "unresolved"
                and not t["recovery"]
                and day == t["settlement"]
            )
        schedule.setdefault(day, {})[t["symbol"]] = t
    assert all(set(schedule[str(d)]) == s for d, s in h.terminals.items())
    return schedule


def run(args):
    h, v, cal, signal, prices = prepare(args, multi=True)
    schedule = terminal_schedule(args, h)
    conversions = []
    sink = Recorder(args.root)
    records = {}
    checks = []
    settings = []

    def replay(variant):
        for k in KEYS:
            p, pool, risk = parameters(k, variant)
            settings.append(
                dict(
                    strategy=k, variant=variant, pool=pool, policy=dict(p, risks=[risk])
                )
            )
            for m, engine in executions(args.market).items():
                b = PairedBook(
                    h,
                    v,
                    p,
                    v.pools[pool],
                    signal,
                    prices,
                    engine,
                    risk=risk,
                    schedule=schedule,
                ).run(cal)
                assert not b.frozen
                for x in b.conversions:
                    print(k, m, variant, x, flush=True)
                    conversions.append(dict(strategy=k, case=m, variant=variant, **x))
                if variant == "main":
                    checks.append(compare_old(args.archive, k, m, b))
                sink.add(b, k, m, variant, reconcile=partial(audit, schedule=schedule))
                records[k, m, variant] = b

    replay("main")
    write(args.root / "reproduced.csv", checks)
    for module, group in GROUPS:
        for variant in group:
            replay(variant)
        assert len(records) == 18
        module.report(args.root, records)
        print(module.__name__, "verified", flush=True)
        records = {key: b for key, b in records.items() if key[2] == "main"}
    write_json(args.root / "scenarios.json", settings)
    write_json(args.root / "conversions.json", conversions)
    write_json(args.root / "days.json", v.days[120:])
    sink.save(VARIANTS)


if __name__ == "__main__":
    run(config())
