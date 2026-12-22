"""Fixed weekly schedules, unchanged shared Turtle. Run a separate, no-cash-limit fill diagnostic."""

from datetime import date
from types import FunctionType
import gc
import json
import math
from settings import context, SRC, OUT, ROOT, BASE, specs, read
from vnpy_research.breadth import plans, digest
from vnpy_research.analytics import summarize
from vnpy_research.execution import Simulator
from vnpy_research.portfolio import Entitlements, money
from vnpy_research.engine import replay_steps
from vnpy_research.random_control import lockstep
from vnpy_research.selectors import Selection
from vnpy_research.reporting import export_market, write_csv


class FullFill(Simulator):
    """Give the unchanged fill engine intraday credit and deduct it before marking."""

    def on_open(self, stamp, prices):
        if not self.pending:
            return
        eligible = [
            s
            for s, _ in self.pending.values()
            if s.side == "BUY" and s.symbol in prices and s.time <= stamp
        ]
        advance = 0
        if eligible:
            exe = self.config.execution
            cost = sum(prices[s.symbol] * s.requested for s in eligible)
            need = (
                cost * (1 + exe.slippage_bps / 10000) * (1 + exe.commission_bps / 10000)
            )
            advance = max(0, need + 1 - self.account.cash)
            self.account.cash += advance
        super().on_open(stamp, prices)
        self.account.cash -= advance


class FullRights(Entitlements):
    def open(self, day):
        due = self.subscribe.get(day, [])
        advance = 0
        if due:
            ceiling = sum(
                money(self.owners[a].shares + 1, a.price) * (1 + a.rights)
                for a in due
                if a in self.owners
            )
            advance = max(0, ceiling + 1 - self.account.cash)
            self.account.cash += advance
        super().open(day)
        self.account.cash -= advance


def bound(fn, **overrides):
    # Bind independent globals for this diagnostic only. Do not change the original module.
    return FunctionType(
        fn.__code__,
        dict(fn.__globals__, **overrides),
        fn.__name__,
        fn.__defaults__,
        fn.__closure__,
    )


def run():
    inp = {
        str(p.relative_to(ROOT)): digest(p)
        for p in [ROOT / "plan.json", *sorted(SRC.rglob("*"))]
        if p.is_file()
    }
    (OUT / "inputs.json").write_text(json.dumps(inp, indent=2))
    m, cfg, h, cal = context()
    print("PIT, rules and CN_10 frozen paths verified", flush=True)
    jobs = {}
    for k in specs:
        table = {}
        for row in read(SRC / "cases" / k / "selections.csv"):
            d = date.fromisoformat(row["effective"])
            a = date.fromisoformat(row["as_of"])
            names = tuple(row["symbols"].split(","))
            assert a < d and set(names) <= set(m.eligible(d)) and len(set(names)) == 10
            table[d] = Selection(d, a, names)
        assert len(table) == 510
        jobs[k] = table
    # Confirm actual account replays against archived selections, orders, signals, trades, entitlements and NAV.
    folder = OUT / "finite"
    folder.mkdir()
    for k, res in zip(jobs, lockstep(m, cfg, h, list(jobs.values())), strict=True):
        stats = summarize(res)
        export_market(folder / k, res, stats)
        for f in (folder / k).glob("*.csv"):
            assert f.read_bytes() == (SRC / "cases" / k / f.name).read_bytes(), (k, f)
    print("All 16 funded ledgers matched", flush=True)
    random = plans(BASE, m, h, 10, 100)
    for n, sch in enumerate(random, 1):
        jobs[f"random{n:03d}"] = sch
    dest = OUT / "unlimited"
    dest.mkdir()
    no_limit = bound(
        lockstep,
        replay_steps=bound(replay_steps, Simulator=FullFill, Entitlements=FullRights),
    )
    assert replay_steps.__globals__["Simulator"] is Simulator
    groups = [list(specs)] + [
        list(jobs)[16 + i : 16 + i + 25] for i in range(0, 100, 25)
    ]
    check = []
    for block in groups:
        for k, res in zip(
            block, no_limit(m, cfg, h, [jobs[k] for k in block]), strict=True
        ):
            assert all(q["equity"] > 0 for q in res.account.curve), k
            assert not any(
                o.reason in ("cash_limited", "insufficient_cash") for o in res.orders
            )
            assert not any(o.reason == "risk_below_lot" for o in res.orders)
            assert all(
                o.requested == o.filled
                for o in res.orders
                if o.side == "BUY" and o.status == "FILLED"
            )
            assert all(
                math.isclose(s.risk, 0.01 * s.equity)
                for s in res.signals
                if s.side == "BUY"
            )
            summary = summarize(res)
            export_market(dest / k, res, summary)
            if k in specs:
                print(
                    k, len(res.account.trades), round(summary["sharpe"], 3), flush=True
                )
            check.append(dict(key=k, **summary))
        print("Complete", len(check), flush=True)
        gc.collect()
    assert len(check) == 116
    write_csv(OUT / "replay_summary.csv", check)
    print(
        "All strategy and control books reconciled; no buying power rejects", flush=True
    )


if __name__ == "__main__":
    run()
