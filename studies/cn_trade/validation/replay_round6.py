"""Reprice individual fills and reconstruct a daily PnL and cash ledger per entry."""

from datetime import date
from bisect import bisect_left
from decimal import Decimal
from functools import partial
from pathlib import Path
import sys
import numpy as np

from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.strategies.round6 import Exit, Panel, NAMES, ratio
from studies.cn_trade.validation.round1 import START, rows, save, same
from studies.cn_trade.validation.replay_round2 import SingleFill, read_fills, audit
from studies.cn_trade.validation.replay_round5 import after_sale
from vnpy_research.portfolio import money


def play(sim, panel, buy, k, cash):
    t = sim.play(buy, k, cash[buy["time"][:10]])
    assert not t["rights"]
    s = t["symbol"]
    start = t["entry"]
    t["post_max"], t["post_end"] = after_sale(sim, t)
    t["buy_signal"] = date.fromisoformat(buy["signal_time"][:10])
    v = panel.at(start, s)
    t["s_ratio"] = ratio(v, 0)
    t["d_ratio"] = ratio(v, 2)
    t["sessions"] = (
        sim.day_idx[t["exit"]] if t["exit"] else len(sim.days)
    ) - sim.day_idx[start]
    return t


def ledger(sim, fills):
    """Original share quantities, cash dividends at payment, receivables from ex date."""
    n = len(sim.days)
    position_value = np.zeros(n)
    cash_flow = np.zeros(n)
    counts = np.zeros(n, dtype=int)
    changes = np.zeros(n)
    split = bisect_left(sim.days, date(2022, 1, 1))
    for t in fills:
        sym = t["symbol"]
        stream = sim.h.daily[sym]
        start = sim.day_idx[t["entry"]]
        end = sim.day_idx[t["exit"]] if t["exit"] else n
        counts[start:end] += 1
        shares = t["shares"]
        mark = t["price"]
        gross_div = 0.0
        cash_flow[start] -= t["cost"]
        prev = 0.0
        t["prior"] = 0.0
        for i in range(start, min(n, end + 1)):
            day = sim.days[i]
            if i > start:
                for e in sim.h.actions.get(day, ()):
                    if e.symbol != sym:
                        continue
                    value = money(shares, e.cash)
                    gross_div += value
                    paid = (
                        bisect_left(sim.days, e.payment)
                        if e.payment and e.payment > day
                        else i
                    )
                    if paid < n:
                        cash_flow[paid] += value
                    shares += int(
                        shares * (Decimal(str(e.bonus)) + Decimal(str(e.transfer)))
                    )
                    mark = round(mark * e.multiplier, 10)
            if i == end:
                pnl = t["net"]
                cash_flow[i] += pnl + t["cost"] - gross_div
            else:
                if day in stream:
                    mark = stream[day].close_price
                position_value[i] += mark * shares
                pnl = mark * shares + gross_div - t["cost"]
            changes[i] += pnl - prev
            prev = pnl
            if i == split - 1:
                t["prior"] = pnl
        same(gross_div, t["dividends"])
        same(prev, t["net"])
        if end < split:
            t["prior"] = t["net"]
        t["post_pnl"] = t["net"] - t["prior"]
    equity = START + np.cumsum(changes)
    cash = START + np.cumsum(cash_flow)
    same(equity[-1] - START, sum(t["net"] for t in fills))
    same(equity[split - 1] - START, sum(t["prior"] for t in fills))
    return [
        dict(
            day=d,
            equity=e,
            cash=c,
            market_value=m,
            positions=count,
            receivable=e - c - m,
        )
        for d, e, c, m, count in zip(
            sim.days, equity, cash, position_value, counts, strict=True
        )
    ]


def verify_curve(folder, curve):
    source = rows(folder / "equity_curve.csv")
    for r, t in zip(source, curve, strict=True):
        assert r["time"][:10] == str(t["day"])
        for key in ("equity", "cash", "market_value", "positions", "receivable"):
            assert abs(float(r[key]) - t[key]) < 0.0001, (
                r["time"],
                key,
                r[key],
                t[key],
            )


def main(run):
    h, _ = load(run)
    panel = Panel.read(run)
    sim = SingleFill(h)
    sim.rule = partial(Exit, panel=panel)
    sim.day_idx = {d: i for i, d in enumerate(sim.days)}
    folder = run / "single"
    folder.mkdir()
    snap(
        run,
        "validation/replay_round2.py",
        "validation/replay_round5.py",
        "validation/replay_round6.py",
        "validation/round1.py",
    )
    for k in NAMES:
        src = run / "accounts" / k
        buys, trades, cash = read_fills(src)
        actual = []
        for b in buys:
            t = play(sim, panel, b, k, cash)
            audit(trades[b["symbol"], b["time"]], t)
            actual.append(t)
        curve = ledger(sim, actual)
        verify_curve(src, curve)
        save(folder / f"{k}.csv", actual)
        print(k, len(actual), "actual entries and cash ledgers checked", flush=True)
    for tag, base in [
        ("fixed", run / "accounts/B"),
        ("turtle", run.parent / "006/accounts/base/S0"),
    ]:
        buys, _, cash = read_fills(base)
        assert len(buys) == (243 if tag == "fixed" else 256)
        for k in NAMES:
            subset = [play(sim, panel, b, k, cash) for b in buys]
            curve = ledger(sim, subset)
            if tag == "fixed":
                if k == "B":
                    verify_curve(base, curve)
                save(folder / f"curve_{k}.csv", curve)
            save(folder / f"{tag}_{k}.csv", subset)
            print(tag, k, len(subset), "locked entries", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
