"""Private R4 replay. Standard entries and exits go through the public broker unchanged."""

import json
import platform
import resource
import shutil
from math import floor

from common import CODE, ROOT, args, dump, history, save, setup, sha

from vnpy_research.analytics import summarize
from vnpy_research.engine import Result
from vnpy_research.execution import Order, Simulator
from vnpy_research.portfolio import Account, Entitlements
from vnpy_research.reporting import export_market
from vnpy_research.strategies import Context, Signal, Turtle

PIN = "0454a162f2054516654974bdf914ea8364a735afe88303b4f3d6b1d9c37a5a4d"


def take(ac, stamp, o, state, active, bars):
    s = o.symbol
    pos = ac.positions.get(s)
    o.time = stamp
    state["cash_before"] = ac.cash
    if state["ex"]:
        o.status, o.reason = "CANCELLED", "ex"
    elif not pos:
        o.status, o.reason = "CANCELLED", "sold"
    elif s not in active:
        o.status, o.reason = "CANCELLED", "left_pool"
    elif s not in bars:
        o.status, o.reason = "CANCELLED", "suspended"
    else:
        o.open_price = bars[s].open_price
        price = o.open_price * 1.0005
        if price < state["first_price"]:
            o.status, o.reason = "CANCELLED", "below_first"
        else:
            assert (
                pos.stop == state["initial_stop"]
                and pos.shares == state["first_qty"]
                and pos.entry_time < stamp
            )
            r = floor(state["remaining"] / (price - pos.stop) / 100) * 100
            c = floor(ac.cash / (price * 1.0005) / 100) * 100
            state.update(risk_limit=r, cash_limit=c)
            q = min(o.requested, r, c)
            if q <= 0:
                o.status, o.reason = (
                    "REJECTED",
                    "risk_below_lot" if not r else "insufficient_cash",
                )
            else:
                o.filled = q
                o.stop = pos.stop
                o.fill_price = price
                o.commission = q * price * 0.0005
                o.status = "FILLED"
                o.reason = (
                    "full"
                    if q == o.requested
                    else "risk_limited"
                    if q == r and r < c
                    else "cash_limited"
                    if c < r
                    else "both_limited"
                )
                ac.cash = max(0.0, ac.cash - price * q - o.commission)
                pos.entry_price = (pos.entry_price * pos.shares + q * price) / (
                    pos.shares + q
                )
                pos.shares += q
                pos.entry_shares += q
                pos.entry_fee += o.commission
                # The custom context keeps the original stop and date. The lot cannot be sold on this open.
                state["done"] = True
    return dict(
        symbol=s,
        entry=state["entry"],
        first_qty=state["first_qty"],
        first_price=state["first_price"],
        initial_stop=state["initial_stop"],
        remaining=state["remaining"],
        signal=o.signal_time.date(),
        day=stamp.date(),
        requested=o.requested,
        open=o.open_price,
        price=o.fill_price,
        cash_before=ac.cash if not o.filled else state["cash_before"],
        risk_limit=state.pop("risk_limit", ""),
        cash_limit=state.pop("cash_limit", ""),
        filled=o.filled,
        fee=o.commission,
        reason=o.reason,
        cash_after=ac.cash,
    )


def simulate(m, ts, h, plan, enabled):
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
            if enabled and o.side == "BUY" and o.reason == "cash_limited":
                states[o.symbol] = dict(
                    entry=day,
                    first_qty=o.filled,
                    first_price=o.fill_price,
                    initial_stop=o.stop,
                    remaining=sig.risk - o.filled * (o.fill_price - o.stop),
                    target=o.requested - o.filled,
                    done=False,
                    ex=False,
                )
        for s, o in sorted(pending.items()):
            attempts.append(take(ac, slot.start, o, states[s], active, bars))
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
            if not st or st["done"] or st["ex"] or not p or s not in active:
                continue
            if len(past) < 55:
                continue
            high = max(v.high_price for v in past[-55:])
            if b.close_price > high and b.close_price >= st["first_price"]:
                sig = Signal(
                    s,
                    slot.end,
                    "ADD",
                    "repeat_breakout",
                    b.close_price,
                    high,
                    model.atr(past),
                    eq,
                    st["remaining"],
                    st["target"],
                    b.close_price - st["initial_stop"],
                )
                signals.append(sig)
                o = Order(s, "ADD", slot.end, st["target"])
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
    prev = out.parent / "004"
    assert sha(prev / "SHA256SUMS") == PIN
    assert "Verified all" in (out / "datasets.log").read_text()
    assert sha(out / "plan.md") == sha(CODE / "experiments/refill_plan.md")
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
    for name in ["base", "refill"]:
        result, attempts = simulate(m, ts, h, plan, name == "refill")
        summary = summarize(result)
        path = out / "accounts" / name
        export_market(path, result, summary)
        if name == "base":
            hashes = {}
            for f in [*path.iterdir(), out / "selections.csv"]:
                key = str(f.relative_to(out))
                assert sha(f) == pins[key] == sha(a.ref / f.name), key
                hashes[key] = pins[key]
            assert len(hashes) == 7 and not attempts
            dump(out / "parity.json", hashes)
        else:
            save(out / "attempts.csv", attempts)
        print(
            name,
            len(result.orders),
            len(attempts),
            sum(r["filled"] > 0 for r in attempts),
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


if __name__ == "__main__":
    main()
