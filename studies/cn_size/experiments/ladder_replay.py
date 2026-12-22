"""Private R4 replay. Standard entries and exits go through the public broker unchanged."""

import json
import platform
import resource
import shutil
from dataclasses import replace
from math import floor, fsum

from common import CODE, ROOT, args, dump, history, save, setup, sha

from vnpy_research.analytics import summarize
from vnpy_research.engine import Result
from vnpy_research.execution import Order, Simulator
from vnpy_research.portfolio import Account, Entitlements
from vnpy_research.reporting import export_market
from vnpy_research.strategies import Context, Signal, Turtle

PIN = "75cf9ccd5b837c124c6bbe58975ef182ca12c29df763a8214c516e5bce3461d8"
FIRST = "aae488a4b6aabf59d1af2bdf15be6aade3f2da59a6c141f436eadaba5c642b88"
CASES = {
    "A": (100, 0),
    "C0": (50, 0),
    "D0": (25, 0),
    "B": (100, 0.5),
    "C": (50, 0.5),
    "D": (25, 0.5),
    "E": (50, 1),
    "C_dyn": (50, 0.5),
}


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
    risk_cap = st["seed"] * 0.01
    r = c = prior = proposed = net = nonoffset = cap_no_offset = ""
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
            nonoffset = fsum(q * max(0, p - proposed) for q, p in st["legs"])
            r = max(0, floor((risk_cap - prior) / (price - proposed) / 100) * 100)
            cap_no_offset = max(
                0, floor((risk_cap - nonoffset) / (price - proposed) / 100) * 100
            )
            c = floor(ac.cash / (price * 1.0005) / 100) * 100
            cap = min(o.requested, r) if name == "C_dyn" else o.requested
            q = min(cap, c)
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
                ac.cash = max(0.0, ac.cash - q * price - o.commission)
                pos.entry_price = (pos.entry_price * pos.shares + q * price) / (
                    pos.shares + q
                )
                pos.shares += q
                pos.entry_shares += q
                pos.entry_fee += o.commission
                pos.stop = proposed
                st["legs"].append((q, price))
                net = fsum(q * (p - proposed) for q, p in st["legs"])
                if name == "C_dyn":
                    assert net <= risk_cap + 1e-6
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
        cap_1pct=r,
        cap_without_offset=cap_no_offset,
        prior_net=prior,
        prior_gross=nonoffset,
        net=net,
        net_pct=100 * net / st["seed"] if net != "" else "",
        amount=o.filled * (o.fill_price or 0),
        commission=o.commission,
        cash_after=ac.cash,
        reason=o.reason,
    )


def simulate(m, ts, h, plan, name):
    assert not h.blocked and h.governed and h.daily_only and m.rules.t_plus_one
    ac = Account(m.initial_cash)
    broker = Simulator(m, ac)
    book = Entitlements(ac, h.actions)
    model = Turtle(ts)
    history = h.completed(ts.history)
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
        h.rebase(history, day)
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
                    st["seed"] * 0.01 if name == "C_dyn" else 0,
                    st["goal"],
                    2 * st["n"],
                )
                signals.append(sig)
                o = Order(s, "ADD", slot.end, st["goal"])
                pending[s] = o
                broker.orders.append(o)
        h.complete(history, day, ts.history)
        book.close(day)
    broker.finish()
    for o in pending.values():
        o.status, o.reason = "EXPIRED", "end_of_backtest"
    ac.trades.extend(p.trade(ac.marks[s]) for s, p in ac.positions.items())
    return Result(m, ac, signals, broker.orders), attempts


def main():
    a = args()
    out = a.run
    prev = out.parent / "005"
    assert sha(prev / "SHA256SUMS") == PIN
    assert "Verified all" in (out / "datasets.log").read_text()
    assert sha(out / "plan.md") == sha(CODE / "experiments/ladder_plan.md")
    pins = {l[66:]: l[:64] for l in (prev / "SHA256SUMS").read_text().splitlines()}
    for k, v in pins.items():
        if k.startswith("accounts/base/") or k in [
            "selections.csv",
            "metrics.csv",
            "buys.csv",
            "deals.csv",
        ]:
            assert sha(prev / k) == v
        if k in [
            "code/experiments/common.py",
            "code/experiments/exposure.py",
            "code/experiments/metrics.py",
        ]:
            assert sha(CODE / k[5:]) == v
    cfg, m, ts, plan = setup(a)
    assert set(m.lots.values()) == {100}
    h = history(a, cfg, m, plan)
    (out / "accounts").mkdir()
    shutil.copyfile(a.ref / "selections.csv", out / "selections.csv")
    files = [
        out / "plan.md",
        a.ref / "source.json",
        a.data / "manifest.json",
        a.data / "cn_actions.csv",
        a.data / "CN.parquet",
        a.benchmark / "manifest.json",
        a.data.parent / "pit_sources_20261216/hs300/2026-12-16.csv",
    ]
    dump(
        out / "inputs.json",
        dict(
            head=json.loads((out / "run.json").read_text())["git_head"],
            prior=PIN,
            first=FIRST,
            cases=CASES,
            python=platform.python_version(),
            source="R4_long",
            batch_size=4096,
            threads=1,
            inputs={str(p): sha(p) for p in files},
            engine={
                str(p.relative_to(ROOT)): sha(p)
                for p in sorted((ROOT / "vnpy_research").rglob("*.py"))
            },
        ),
    )
    first = out.parent / "001"
    assert sha(first / "SHA256SUMS") == FIRST
    refs = {l[66:]: l[:64] for l in (first / "SHA256SUMS").read_text().splitlines()}
    proof = {}
    all_orders = []
    for name, (bp, step) in CASES.items():
        if step:
            assert len(proof) == 3
        result, attempts = simulate(
            m, replace(ts, risk_per_trade=bp / 10000), h, plan, name
        )
        stats = summarize(result)
        folder = out / "accounts" / name
        export_market(folder, result, stats)
        if step == 0:
            assert not attempts
            proof[name] = {}
            for path in [*folder.iterdir(), out / "selections.csv"]:
                key = f"accounts/{bp:03d}bp/{path.name}"
                assert sha(path) == sha(first / key) == refs[key], key
                if name == "A":
                    oldkey = (
                        "selections.csv"
                        if path.name == "selections.csv"
                        else "accounts/base/" + path.name
                    )
                    assert sha(path) == pins[oldkey] == sha(a.ref / path.name)
                proof[name][path.name] = sha(path)
            assert len(proof[name]) == 7
            if len(proof) == 3:
                dump(out / "parity.json", proof)
        all_orders.extend(attempts)
        print(
            name,
            len(result.orders),
            len(attempts),
            sum(r["filled"] > 0 for r in attempts),
            *[
                stats[k]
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
    save(out / "attempts.csv", all_orders)
    save(out / "additions.csv", [r for r in all_orders if r["filled"]])
    save(
        out / "fills.csv",
        [
            dict(
                account=r["account"],
                date=r["day"],
                symbol=r["symbol"],
                shares=r["filled"],
                layer=r["layer"],
            )
            for r in all_orders
            if r["filled"]
        ],
    )


if __name__ == "__main__":
    main()
