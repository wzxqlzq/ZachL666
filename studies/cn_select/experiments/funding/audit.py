"""Reconcile real accounts and simulate each rejected order in isolation using vnpy_research."""

from pathlib import Path
from collections import defaultdict
from datetime import date
from dataclasses import replace
import csv
import json
import os
import numpy as np
from vnpy_research.breadth import verify, digest
from vnpy_research.config import parse_config
from vnpy_research.data import prepare
from vnpy_research.portfolio import Account, Entitlements
from vnpy_research.execution import Simulator
from vnpy_research.strategies import Context, Turtle
from vnpy_research.selectors import Selection
from vnpy_research.random_control import lockstep

ROOT = Path(os.environ["FUNDING_RUN"]).resolve()
DATA = Path("research_data/pit_cn_us_20261216")
BASE = Path("research_data/random_pit_weekly_v1")
SRC = ROOT / "input"
OUT = ROOT / "output"
KEYS = json.loads((ROOT/"plan.json").read_text())["keys"]
OUT.mkdir(exist_ok=True)


def read(f):
    with f.open(encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def write(f, records):
    with (OUT / f).open("w", encoding="utf-8-sig", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(records[0]))
        w.writeheader()
        w.writerows(records)


def setup():
    cfg0 = json.loads((SRC / "inputs.json").read_text())
    assert digest(DATA / "manifest.json") == cfg0["pit"]
    assert digest(BASE / "manifest.json") == cfg0["benchmark"]
    assert digest(DATA / "CN.parquet") == cfg0["cn_parquet"]
    cfg = parse_config(cfg0["source"], base=Path("examples"))
    verify(cfg, DATA, BASE)
    m = cfg.markets[0]
    h = prepare(cfg, m, DATA, False)
    assert (
        len(h.sessions) == 2417
        and not h.blocked
        and not h.dividends
        and not h.liquidations
    )
    schedule = []
    for k in KEYS:
        more = {}
        for r in read(SRC / k / "selections.csv"):
            day, prior = map(date.fromisoformat, [r["effective"], r["as_of"]])
            syms = tuple(r["symbols"].split(","))
            assert prior < day and set(syms).issubset(m.eligible(day))
            more[day] = Selection(day, prior, syms)
        assert sum(len(x.symbols) == 10 for x in more.values()) == 510
        schedule.append(more)
    return m, cfg.experiments[0].strategy, h, schedule


def run():
    m, settings, h, sched = setup()
    days = sorted(h.sessions)
    at = {day: i for i, day in enumerate(days)}
    print("PIT and frozen baseline verified", flush=True)
    runs = dict(zip(KEYS, lockstep(m, settings, h, sched), strict=True))
    assert len(days) == len(read(SRC / "market.csv"))
    symbols = set()
    for key, res in runs.items():
        for r, c in zip(
            read(SRC / key / "equity_curve.csv"), res.account.curve, strict=True
        ):
            assert str(c["time"]) == r["time"]
            for col in ["equity", "cash", "market_value", "positions", "receivable"]:
                assert abs(float(r[col]) - c[col]) < 1e-5
        for r, o in zip(read(SRC / key / "orders.csv"), res.orders, strict=True):
            for field in r:
                val = getattr(o, field)
                assert ("" if val is None else str(val)) == r[field], (
                    field,
                    r[field],
                    val,
                )
            symbols.add(o.symbol)
        print(key, len(res.orders), len(res.account.trades), flush=True)
    # Common pre-close channels indexed by date, rebased through that session's actions.
    past = h.completed(settings.history)
    model = Turtle(settings)
    actions = defaultdict(lambda: defaultdict(list))
    for d, events in h.actions.items():
        for a in events:
            actions[a.symbol][d].append(a)
    # Each account gets its own order book. Never feed a shadow fill back to the strategy.
    start = defaultdict(list)
    tape = []
    ledger = []
    for k, res in runs.items():
        signals = {(s.symbol, s.time, s.side): s for s in res.signals}
        for o in res.orders:
            if o.side != "BUY" or (
                o.status != "FILLED" and o.reason != "insufficient_cash"
            ):
                continue
            sig = signals[o.symbol, o.signal_time, o.side]
            assert at[o.time.date()] == at[o.signal_time.date()] + 1, (sig.time, o.time)
            start[o.time.date()].append((k, sig, o))
    active = []
    for i, d in enumerate(days):
        h.rebase(past, d)
        slot = h.sessions[d][0]
        for k, sig, o in start[d]:
            s = o.symbol
            qty = o.filled or o.requested
            # Use the actual filled lot for control trades, including partial executions.
            acc = Account(2 * qty * o.open_price + 1e6)
            broker = Simulator(m, acc)
            broker.submit(sig)
            book = Entitlements(acc, actions[s])
            active.append(
                dict(
                    k=k,
                    o=o,
                    s=s,
                    sig=sig,
                    acc=acc,
                    broker=broker,
                    book=book,
                    qty=qty,
                    peak=-np.inf,
                    peakday=None,
                    mult=1,
                    prev=0,
                )
            )
        keep = []
        for a in active:
            k, o, s, sig, acc, broker, book, qty = [
                a[j] for j in ["k", "o", "s", "sig", "acc", "broker", "book", "qty"]
            ]
            first = d == o.time.date()
            book.open(d)
            acc.settle(slot.start, h.settlements.get(d, {}), m.terminal_policy)
            for event in actions[s].get(d, []):
                broker.adjust(event)
                if not first:
                    a["mult"] *= event.multiplier
            if first:
                live, order = broker.pending[s]
                assert live.requested == o.requested
                if qty != live.requested:
                    broker.pending[s] = (replace(live, requested=qty), order)
                    order.requested = qty
            bar = h.execution_bar(s, slot.start)
            broker.on_open(slot.start, {s: bar.open_price} if bar else {})
            if bar:
                acc.marks[s] = bar.close_price
            if first:
                entry = broker.orders[0]
                assert (
                    entry.status == "FILLED"
                    and entry.open_price == o.open_price
                    and entry.filled == qty
                )
                if o.filled:
                    assert entry.stop == o.stop and entry.fill_price == o.fill_price
            pos = acc.positions.get(s)
            if pos and bar:
                peak = 100 * (bar.close_price / (pos.entry_price * a["mult"]) - 1)
                if peak > a["peak"]:
                    a["peak"] = peak
                    a["peakday"] = d
                if not broker.pending:
                    ctx = Context(
                        bar,
                        slot.end,
                        past[s],
                        acc.equity,
                        m.lots[s],
                        pos.shares,
                        pos.stop,
                    )
                    sell = model.on_bar(ctx)
                    if sell:
                        broker.submit(sell)
            book.close(d)
            trade = pos.trade(acc.marks[s]) if pos else acc.trades[0]
            pnl = trade["net_pnl"]
            if o.filled:
                ledger.append(
                    dict(
                        key=k,
                        day=d,
                        symbol=s,
                        mv=acc.market_value,
                        net_change=pnl - a["prev"],
                        entry=o.time.date(),
                    )
                )
            a["prev"] = pnl
            if pos and i < len(days) - 1:
                keep.append(a)
                continue
            tape.append(
                dict(
                    key=k,
                    symbol=s,
                    entry=o.time.date(),
                    kind=(
                        "rejected"
                        if not o.filled
                        else "partial"
                        if o.reason
                        else "full"
                    ),
                    signal=sig.time.date(),
                    requested=o.requested,
                    filled=o.filled,
                    entry_price=trade["entry_price"],
                    prior_usage=100
                    * runs[k].account.curve[at[o.time.date()] - 1]["market_value"]
                    / sig.equity,
                    weight=100 * o.filled * trade["entry_price"] / sig.equity,
                    exit=d if not pos else "",
                    reason=trade["exit_reason"],
                    peak=a["peak"],
                    peakday=a["peakday"],
                    net=trade["return_pct"],
                    pnl=pnl if o.filled else "",
                    days=i - at[o.time.date()] + int(bool(pos)),
                )
            )
        active = keep
        h.complete(past, d, settings.history)
    for k, res in runs.items():
        real = {(r["symbol"], r["entry_time"].date()): r for r in res.account.trades}
        actual = [r for r in tape if r["key"] == k and r["filled"]]
        assert len(actual) == len(real)
        for row in actual:
            t = real[row["symbol"], row["entry"]]
            assert row["exit"] == (t["exit_time"].date() if t["exit_time"] else "")
            assert (
                row["reason"] == t["exit_reason"]
                and abs(row["pnl"] - t["net_pnl"]) < 1e-5
            )
        values = np.zeros((len(days), 2))
        for r in ledger:
            if r["key"] == k:
                values[at[r["day"]]] += [r["mv"], r["net_change"]]
        np.testing.assert_allclose(
            values[:, 0],
            [c["market_value"] for c in res.account.curve],
            atol=1e-5,
            rtol=0,
        )
        np.testing.assert_allclose(
            values[:, 1],
            np.diff([m.initial_cash] + [c["equity"] for c in res.account.curve]),
            atol=1e-5,
            rtol=0,
        )
        print("Daily values, P&L and actual fills matched:", k, len(actual), flush=True)
    write("holdings.csv", ledger)
    write(
        "all_orders_tracked.csv",
        sorted(tape, key=lambda t: (t["key"], t["entry"], t["symbol"])),
    )
    (OUT / "validation.json").write_text(
        json.dumps(
            {
                "sessions": len(days),
                "benchmark": digest(BASE / "manifest.json"),
                "pit": digest(DATA / "manifest.json"),
                "files": {
                    str(p.relative_to(SRC)): digest(p)
                    for p in sorted(SRC.rglob("*"))
                    if p.is_file()
                },
                "orders_tracked": len(tape),
                "reconciled": True,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    run()
