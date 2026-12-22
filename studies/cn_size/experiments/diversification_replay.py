"""Private R4 replay. Finite orders keep the original broker. Debt is carried as negative cash."""

import json
import os
import platform
import resource
import shutil
from dataclasses import replace
from math import floor, fsum

from common import CODE, ROOT, args, dump, history, save, setup, sha

from vnpy_research.analytics import summarize
from vnpy_research.engine import Result
from vnpy_research.execution import Order, Simulator
from vnpy_research.portfolio import Account, Entitlements, Position
from vnpy_research.reporting import export_market
from vnpy_research.strategies import Context, Signal, Turtle

PIN = "0c574784edaaeeb05208cd1a53c160c4ab5fa5d98f75340a4c36f0db6d753709"
FIRST = "aae488a4b6aabf59d1af2bdf15be6aade3f2da59a6c141f436eadaba5c642b88"
BATCHES = [
    ["F10000", "F1000L", "F05000", "F0500L"],
    ["F02500", "F0250L", "F07500", "F0750L"],
    ["F03500", "F0350L", "F01250", "F0125L"],
    ["U05000", "U0500L", "U02500", "U0250L"],
]
CASES = {
    name: (int(name[1:-1]) / 1e5, 0.5 if name.endswith("L") else 0)
    for batch in BATCHES
    for name in batch
}
MATCH = {
    "F10000": "A",
    "F1000L": "B",
    "F05000": "C0",
    "F0500L": "C",
    "F02500": "D0",
    "F0250L": "D",
}


class CreditBroker(Simulator):
    """Sell normally. Buy the full requested size without touching the equity denominator."""

    def on_open(self, stamp, prices):
        buys = {
            s: self.pending.pop(s)
            for s in list(self.pending)
            if self.pending[s][0].side == "BUY"
        }
        super().on_open(stamp, prices)
        ac = self.account
        for s, (sig, o) in sorted(buys.items()):
            if s not in prices or stamp < sig.time:
                self.pending[s] = (sig, o)
                continue
            assert s not in ac.positions
            o.time = stamp
            o.open_price = prices[s]
            qty = sig.requested
            if qty <= 0:
                o.status, o.reason = "REJECTED", "risk_below_lot"
                continue
            px = prices[s] * 1.0005
            fee = qty * px * 0.0005
            o.stop = max(0.0, px - sig.stop_distance)
            ac.cash = ac.cash - qty * px - fee
            ac.positions[s] = Position(s, qty, stamp, px, fee, o.stop)
            ac.marks[s] = px
            o.status, o.filled, o.fill_price, o.commission = "FILLED", qty, px, fee


def take(ac, stamp, o, st, active, bars, name):
    s = o.symbol
    o.time = stamp
    pos = ac.positions[s]
    last = st["legs"][-1][1]
    n = st["n"]
    threshold = last + CASES[name][1] * n
    prev = ac.cash
    old = pos.stop
    layer = len(st["legs"]) + 1
    credit = name.startswith("U")
    c = prior = proposed = net = ""
    if st["ex"]:
        o.status, o.reason = "CANCELLED", "ex"
    elif s not in active:
        o.status, o.reason = "CANCELLED", "left_pool"
    elif s not in bars:
        o.status, o.reason = "CANCELLED", "suspended"
    else:
        o.open_price = bars[s].open_price
        price = o.open_price * 1.0005
        if price < last:
            o.status, o.reason = "CANCELLED", "below_last"
        else:
            proposed = max(old, price - 2 * n)
            prior = fsum(q * (p - proposed) for q, p in st["legs"])
            c = max(0, floor(ac.cash / (price * 1.0005) / 100) * 100)
            cap = o.requested
            q = cap if credit else min(cap, c)
            if not q:
                o.status, o.reason = (
                    "REJECTED",
                    "risk_below_lot" if not cap else "insufficient_cash",
                )
            else:
                o.status = "FILLED"
                o.reason = (
                    "full"
                    if q == o.requested
                    else "cash_limited"
                    if q < cap
                    else "risk_limited"
                )
                o.filled = q
                o.fill_price = price
                o.commission = q * price * 0.0005
                o.stop = proposed
                ac.cash = ac.cash - q * price - o.commission
                if not credit:
                    ac.cash = max(0.0, ac.cash)
                pos.entry_price = (pos.entry_price * pos.shares + q * price) / (
                    pos.shares + q
                )
                pos.shares += q
                pos.entry_shares += q
                pos.entry_fee += o.commission
                pos.stop = proposed
                st["legs"].append((q, price))
                net = fsum(q * (p - proposed) for q, p in st["legs"])

    return dict(
        account=name,
        day=stamp.date(),
        symbol=s,
        filled=o.filled,
        layer=layer,
        entry=st["entry"],
        signal=o.signal_time.date(),
        N=n,
        seed=st["seed"],
        requested=o.requested,
        last=last,
        threshold=threshold,
        open=o.open_price,
        fill_price=o.fill_price,
        old_stop=old,
        proposal=proposed,
        stop=pos.stop,
        cash_before=prev,
        cash_limit=c,
        prior_net=prior,
        net=net,
        net_pct=100 * net / st["seed"] if net != "" else "",
        amount=o.filled * (o.fill_price or 0),
        commission=o.commission,
        cash_after=ac.cash,
        reason=o.reason,
    )


def simulate(m, ts, h, plan, name, history):
    assert not h.blocked and h.governed and h.daily_only and m.rules.t_plus_one
    ac = Account(m.initial_cash)
    broker = (CreditBroker if name.startswith("U") else Simulator)(m, ac)
    book = Entitlements(ac, h.actions)
    model = Turtle(ts)

    active = set()
    ended = set()
    states = {}
    pending = {}
    attempts = []
    signals = []
    for day, slots in sorted(h.sessions.items()):
        assert len(slots) == 1
        slot = slots[0]
        if day in plan:
            active = set(plan[day].symbols) - ended
            broker.cancel_unselected(active, slot.start)
        ac.pay_dividends(day, h.dividends)
        ac.distribute(day, h.liquidations.get(day, {}))
        book.open(day)
        if day in h.terminals:
            end = h.terminals[day]
            ended.update(end)
            active.difference_update(end)
            for s in end & broker.pending.keys():
                _, o = broker.pending.pop(s)
                o.status, o.reason, o.time = "CANCELLED", "terminal", slot.start
        ac.settle(slot.start, h.settlements.get(day, {}), m.terminal_policy)

        for ev in h.actions.get(day, []):
            broker.adjust(ev)
            if ev.symbol in states:
                states[ev.symbol]["ex"] = True
        symbols = sorted((active | ac.positions.keys()) - ended)
        bars = {
            s: b for s in symbols if (b := h.execution_bar(s, slot.start)) is not None
        }
        regular = list(broker.pending.values())
        broker.on_open(slot.start, {s: b.open_price for s, b in bars.items()})
        for sig, o in regular:
            if not o.filled:
                continue
            states.pop(o.symbol, None)
            if o.side == "BUY" and CASES[name][1]:
                states[o.symbol] = dict(
                    entry=day,
                    legs=[(o.filled, o.fill_price)],
                    seed=sig.equity,
                    n=sig.stop_distance / 2,
                    goal=o.requested,
                    ex=False,
                )
        for s, o in sorted(pending.items()):
            attempts.append(take(ac, slot.start, o, states[s], active, bars, name))
        pending = {}
        ac.marks.update({s: b.close_price for s, b in bars.items()})
        ac.record(slot.end, set(bars))
        ac.curve[-1]["close_only"] = ""
        eq = ac.equity
        for s, b in bars.items():
            if s in broker.pending:
                continue
            p = ac.positions.get(s)
            if not p and s not in active:
                continue
            past = history[s][-ts.history :]
            ctx = Context(
                b,
                slot.end,
                past,
                eq,
                m.lots[s],
                p.shares if p else 0,
                p.stop if p else 0,
            )
            sig = model.on_bar(ctx)
            if sig and sig.side == "BUY" and eq <= 0:
                continue
            if sig:
                signals.append(sig)
                broker.submit(sig)
                continue
            st = states.get(s)
            if not st or not p or st["ex"] or s not in active or len(st["legs"]) >= 4:
                continue
            line = st["legs"][-1][1] + CASES[name][1] * st["n"]
            if b.close_price >= line:
                sig = Signal(
                    s,
                    slot.end,
                    "ADD",
                    "ladder",
                    b.close_price,
                    line,
                    st["n"],
                    eq,
                    0,
                    st["goal"],
                    2 * st["n"],
                )
                signals.append(sig)
                o = Order(s, "ADD", slot.end, st["goal"])
                pending[s] = o
                broker.orders.append(o)

        book.close(day)
        yield day
    broker.finish()
    for o in pending.values():
        o.status, o.reason = "EXPIRED", "end_of_backtest"
    ac.trades.extend(p.trade(ac.marks[s]) for s, p in ac.positions.items())
    return Result(m, ac, signals, broker.orders), attempts


def main():
    a = args()
    out = a.run
    ix = int(os.environ["SIZE_BATCH"])
    prev = out.parent / "006"
    first = out.parent / "001"
    assert sha(prev / "SHA256SUMS") == PIN and sha(first / "SHA256SUMS") == FIRST
    assert "Verified all" in (out / "datasets.log").read_text()
    assert sha(out / "plan.md") == sha(CODE / "experiments/diversification_plan.md")
    refs = {
        z: {l[66:]: l[:64] for l in (z / "SHA256SUMS").read_text().splitlines()}
        for z in [prev, first]
    }
    for k in [
        "common.py",
        "metrics.py",
        "exposure.py",
        "ladder_replay.py",
        "ladder_audit.py",
    ]:
        assert sha(CODE / "experiments" / k) == refs[prev]["code/experiments/" + k]
    cfg, m, ts, plan = setup(a)
    assert set(m.lots.values()) == {100}
    h = history(a, cfg, m, plan)
    if not ix:
        (out / "accounts").mkdir()
        shutil.copyfile(a.ref / "selections.csv", out / "selections.csv")
        inputs = [
            out / "plan.md",
            a.ref / "source.json",
            a.data / "manifest.json",
            a.data / "CN.parquet",
            a.data / "cn_actions.csv",
            a.benchmark / "manifest.json",
            prev / "positions.csv",
        ]
        assert sha(prev / "positions.csv") == refs[prev]["positions.csv"]
        dump(
            out / "inputs.json",
            dict(
                head=json.loads((out / "run.json").read_text())["git_head"],
                python=platform.python_version(),
                prior=PIN,
                first=FIRST,
                cases=CASES,
                source="R4_long",
                batch=4096,
                threads=1,
                inputs={str(f): sha(f) for f in inputs},
                engine={
                    str(f.relative_to(ROOT)): sha(f)
                    for f in sorted((ROOT / "vnpy_research").rglob("*.py"))
                },
            ),
        )
    else:
        assert (out / f"replay{ix - 1}.json").exists()
    past = h.completed(ts.history)
    tasks = {
        n: simulate(m, replace(ts, risk_per_trade=CASES[n][0]), h, plan, n, past)
        for n in BATCHES[ix]
    }
    for d in sorted(h.sessions):
        h.rebase(past, d)
        for stream in tasks.values():
            assert next(stream) == d
        h.complete(past, d, ts.history)
    audit = {}
    for name, stream in tasks.items():
        try:
            next(stream)
        except StopIteration as finished:
            result, attempts = finished.value
        folder = out / "accounts" / name
        assert min(p["equity"] for p in result.account.curve) > 0, (
            "Review zero-equity path separately"
        )
        summary = summarize(result)
        export_market(folder, result, summary)
        if attempts:
            save(folder / "attempts.csv", attempts)
        proof = {}
        if name in MATCH or name == "F07500":
            source = prev if name in MATCH else first
            folderref = "accounts/" + MATCH.get(name, "075bp") + "/"
            for k in [
                "orders.csv",
                "signals.csv",
                "trades.csv",
                "entitlements.csv",
                "summary.json",
                "equity_curve.csv",
                "selections.csv",
            ]:
                key = k if source == prev and k == "selections.csv" else folderref + k
                f = (out if k == "selections.csv" else folder) / k
                assert sha(f) == refs[source][key] == sha(source / key), (name, k)
                if name == "F10000":
                    assert sha(a.ref / k) == sha(f)
                proof[k] = sha(f)
        audit[name] = dict(
            proof=proof,
            attempts=len(attempts),
            adds=sum(bool(r["filled"]) for r in attempts),
            final=summary["final_equity"],
            lowest_equity=min(p["equity"] for p in result.account.curve),
        )
        print(
            name,
            len(proof),
            len(attempts),
            audit[name]["adds"],
            *[
                summary[k]
                for k in [
                    "final_equity",
                    "annualized_pct",
                    "sharpe",
                    "max_drawdown_pct",
                ]
            ],
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            flush=True,
        )
    dump(out / f"replay{ix}.json", audit)


if __name__ == "__main__":
    main()
