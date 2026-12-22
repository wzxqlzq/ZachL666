"""Replay four isolated accounts. Only rank-path on_open gets a private sort binding."""

from bisect import bisect_right
from datetime import date
from types import FunctionType
from math import isclose
import json
from settings import ROOT, SRC, OUT, read, write, digest, context, specs
from vnpy_research.random_control import lockstep
from vnpy_research.engine import replay_steps
from vnpy_research.execution import Simulator
from vnpy_research.breadth import project
from vnpy_research.reporting import export_market
from vnpy_research.analytics import summarize


def local(fn, **bindings):
    return FunctionType(
        fn.__code__,
        dict(fn.__globals__, **bindings),
        fn.__name__,
        fn.__defaults__,
        fn.__closure__,
    )


def manifest(n):
    return {
        s.split(maxsplit=1)[1]: s.split(maxsplit=1)[0]
        for s in (SRC / f"{n}.sha256").read_text().splitlines()
    }


old = manifest("011")
assert (
    digest(ROOT / "plan.json")
    == (ROOT / "registered.txt").read_text().splitlines()[1].split()[0]
)
for q in SRC.rglob("*"):
    if q.is_file() and q.suffix != ".sha256":
        n = str(q.relative_to(SRC))
        if n == "base_weekly.csv":
            v = manifest("006")["output/" + n]
        else:
            v = (
                old.get("input/" + n)
                if n.startswith(("schedules/", "inputs.json", "books.csv"))
                else old["output/" + n]
            )
        assert digest(q) == v, n
(OUT / "inputs.json").write_text(
    json.dumps(
        {
            str(q.relative_to(ROOT)): digest(q)
            for q in [ROOT / "plan.json", *sorted(SRC.rglob("*"))]
            if q.is_file()
        },
        indent=2,
    )
)
weeks = {}
days = {}
for k in specs:
    ranks = {}
    frozen = {q["effective"]: q for q in read(SRC / f"schedules/{k}.csv")}
    for r in read(SRC / "base_weekly.csv"):
        if r["key"] != k:
            continue
        w = r["week"]
        ordered = r["ordered"].split(",")
        assert (
            w not in ranks
            and not r["excluded"]
            and len(set(ordered)) == len(ordered) == 10
        )
        assert r["asof"] == frozen[w]["as_of"] < w
        assert sorted(ordered) == frozen[w]["symbols"].split(",")
        ranks[w] = (r["asof"], {s: i for i, s in enumerate(ordered, 1)})
    assert len(ranks) == len(frozen) == 510
    weeks[k] = ranks
    days[k] = sorted(ranks)
print("Both as-of ordered books match 510 frozen schedules")
trace = []


def broker_for(k, mode):
    def ranking(sig):
        d = sig.time.date().isoformat()
        w = days[k][bisect_right(days[k], d) - 1]
        a, table = weeks[k][w]
        assert a < w <= d
        return w, a, table.get(sig.symbol, 99)

    def priority(pending, *, key):
        def new(pair):
            s = pair[0]
            if s.side == "SELL":
                return (0, 0, s.symbol)
            return (1, ranking(s)[2], s.symbol)

        return sorted(pending, key=new)

    execute = (
        Simulator.on_open
        if mode == "code"
        else local(Simulator.on_open, sorted=priority)
    )

    class Observed(Simulator):
        def on_open(self, stamp, prices):
            eligible = [
                (s, o)
                for s, o in self.pending.values()
                if s.time <= stamp and s.symbol in prices
            ]
            before = self.account.cash
            execute(self, stamp, prices)
            avail = before
            for s, o in sorted(eligible, key=lambda pair: pair[0].symbol):
                if s.side == "SELL" and o.status == "FILLED":
                    avail += o.filled * o.fill_price - o.commission
            remaining = avail
            for s, o in eligible:
                if s.side != "BUY":
                    continue
                sym = s.symbol
                w, a, r = ranking(s)
                assert o.status in ("FILLED", "REJECTED") and o.reason in (
                    "",
                    "cash_limited",
                    "insufficient_cash",
                )
                assert s.requested == o.requested > 0
                trace.append(
                    dict(
                        key=k,
                        mode=mode,
                        day=stamp.date().isoformat(),
                        symbol=sym,
                        signal=s.time.date().isoformat(),
                        week=w,
                        asof=a,
                        rank=r,
                        available=avail,
                        lot=self.config.lots[sym],
                        requested=s.requested,
                        op=prices[sym],
                        filled=o.filled,
                        commission=o.commission,
                        status=o.reason or "full",
                        end_cash=self.account.cash,
                    )
                )
                remaining -= o.filled * (o.fill_price or 0) + o.commission
            assert isclose(remaining, self.account.cash, abs_tol=1e-5)

    return Observed


m, cfg, h, cal = context()
assert m.initial_cash == 10000000
print("Full PIT and CN_10 digests validated")
jobs = {}
routing = {}
for k in specs:
    for mode in ("code", "rank"):
        sc = project(
            cal, {date.fromisoformat(w): tuple(t) for w, (a, t) in weeks[k].items()}, 10
        )
        assert len(sc) == 510
        for d, s in sc.items():
            a, t = weeks[k][str(d)]
            assert (
                str(s.as_of) == a
                and set(s.symbols) == set(t)
                and set(t) <= set(m.eligible(d))
            )
        jobs[k, mode] = sc
        routing[id(sc)] = local(replay_steps, Simulator=broker_for(k, mode))


def route(market, settings, hist, model, schedule, past, bars):
    return routing[id(schedule)](market, settings, hist, model, schedule, past, bars)


engine = local(lockstep, replay_steps=route)
for mode in ["code", "rank"]:
    (OUT / mode).mkdir()
checked = []
for (k, mode), res in zip(jobs, engine(m, cfg, h, list(jobs.values())), strict=True):
    path = OUT / mode / k
    summary = summarize(res)
    export_market(path, res, summary)
    if mode == "code":
        for q in sorted(path.glob("*.csv")):
            sha = digest(q)
            assert sha == old[f"output/finite/{k}/{q.name}"], q
            checked.append(dict(key=k, file=q.name, sha256=sha, rows=len(read(q))))
    print(k, mode, summary["fills"], summary["closed"], summary["sharpe"])
assert len(checked) == 10
write("ledger_check.csv", checked)
write("opening.csv", trace)
print("10 complete baseline ledgers byte-identical. Executable buys:", len(trace))
