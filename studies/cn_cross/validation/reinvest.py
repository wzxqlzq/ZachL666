"""Reconstruct virtual sell days from raw quotes; audit every day's cash and orders."""

from collections import defaultdict
from decimal import Decimal
from math import floor, fsum
from pathlib import Path
import json
import sys
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write, book, INITIAL
from studies.cn_cross.validation.audit import verify_book


def eq(a, b):
    assert abs(float(a) - float(b)) < 1.0e-5, (a, b)


def sell_date(tr, days, idx, quotes, events):
    s = tr["symbol"]
    bars = quotes[s]
    day = idx[tr["entry_time"][:10]]
    start = np.flatnonzero(bars[:day, 4])[-20]
    stop = None
    lows = []
    wait, when, why = "", "", ""
    units = int(tr["entry_shares"])
    for i in range(start, len(days)):
        if i == day:
            stop = float(tr["stop"])
            # trades.csv records the closing adjusted stop. Caller supplies the original stop.
        if i in events[s]:
            e = events[s][i]
            mult = float(e["multiplier"])
            lows = [round(u * mult, 10) for u in lows]
            if i > day:
                stop = round(stop * mult, 10)
                extra = int(units * (Decimal(e["bonus"]) + Decimal(e["transfer"])))
                if extra > 0:
                    units += extra
                    wait = max(wait, e["listing"])
        if bars[i, 4] <= 0:
            continue
        if when:
            if days[i] >= wait:
                return when, why, days[i]
            continue
        if i >= day:
            price = bars[i, 3]
            if price <= stop or price < min(lows):
                when = days[i]
                why = "fixed_stop" if price <= stop else "breakdown"
        lows = lows[-19:] + [float(bars[i, 2])]
    return when, why, ""


def transactions(folder):
    ledger = defaultdict(list)
    for r in read(folder / "orders.csv"):
        if r["status"] == "FILLED" or r["reason"] in (
            "insufficient_cash",
            "risk_below_lot",
        ):
            ledger[r["time"][:10]].append(r)
    return {
        d: sorted(rows, key=lambda r: (r["side"] != "SELL", r["symbol"]))
        for d, rows in ledger.items()
    }


def verify_cash(folder, mode, clocks, trail):
    flows = transactions(folder)
    income = defaultdict(float)
    for r in read(folder / "entitlements.csv"):
        assert r["kind"] == "ex" and float(r["cash_change"]) >= 0
        income[r["day"]] += float(r["cash_change"])
    dates = read(folder / "equity_curve.csv")
    cash = INITIAL
    holdings = {}
    saved = defaultdict(float)
    unlock = defaultdict(float)
    frozen = 0
    rejects = 0
    for r, z in zip(dates, trail, strict=True):
        d = z["day"]
        assert d == r["time"][:10]
        cash += income[d]
        frozen -= unlock[d]
        for o in flows.get(d, []):
            s = o["symbol"]
            qty = int(o["filled"])
            if o["side"] == "BUY":
                price = float(o["open_price"]) * 1.0005
                limit = floor(max(0, cash - frozen) / (price * 1.0005) / 100) * 100
                assert qty == min(int(o["requested"]), limit), (d, s, o, limit)
                if not qty:
                    rejects += 1
                    continue
                assert s not in holdings
                holdings[s] = clocks[s, d]
                cash -= qty * price * 1.0005
            else:
                c = holdings.pop(s)
                assert c["exit"] == d
                net = qty * float(o["open_price"]) * 0.9995 * 0.9995
                eq(c["net"], net)
                cash += net
                if (mode == "hold" or (mode == "local" and d > "2019-04-08")) and (
                    not c["release"] or c["release"] > d
                ):
                    frozen += net
                    saved[d] += net
                    unlock[c["release"]] += net
                    eq(c["held"], net)
                else:
                    eq(c["held"], 0)
        assert len(holdings) == int(r["positions"])
        assert cash - frozen >= -1e-5
        for a, b in [
            (cash, r["cash"]),
            (saved[d], z["frozen"]),
            (unlock[d], z["released"]),
            (frozen, z["locked"]),
            (cash - frozen, z["available"]),
            (r["equity"], z["equity"]),
        ]:
            eq(a, b)
    return rejects


def main(run, data):
    assert __debug__ and run.resolve().parent == Path("results/cn_cross").resolve()
    assert (
        verify("cn_cross") == json.loads((run / "run.json").read_bytes())["references"]
    )
    inp = json.loads((run / "inputs.json").read_bytes())
    assert (
        data == Path(inp["data"]) and digest(data / "manifest.json") == inp["manifest"]
    )
    assert digest(run / "bars.npy") == inp["bar_sha"]
    checked = read(run / "checked.csv")
    assert len(checked) == 24
    for r in checked:
        assert digest(run / "accounts/base" / r["case"] / r["name"]) == r["sha"]
    raw = np.load(run / "bars.npy", mmap_mode="r")
    days = inp["days"]
    idx = {d: i for i, d in enumerate(days)}
    quotes = {s: raw[i] for i, s in enumerate(inp["symbols"])}
    events = defaultdict(dict)
    actions = {}
    factors = defaultdict(dict)
    for r in read(data / "cn_actions.csv"):
        if r["ex"] in idx:
            s = r["symbol"]
            events[s][idx[r["ex"]]] = r
            factors[s][idx[r["ex"]]] = actions[s, r["ex"]] = float(r["multiplier"])
    report = []
    for tag, cases in (("base", "ABCD"), ("hold", "BD"), ("local", "BD")):
        for k in cases:
            folder = run / "accounts" / tag / k
            clocks = {
                (r["symbol"], r["buy"]): r
                for r in read(run / "flows" / f"{tag}_{k}_clocks.csv")
            }
            log = read(run / "flows" / f"{tag}_{k}_cash.csv")
            orders = read(folder / "orders.csv")
            starts = {
                (o["symbol"], o["time"][:10]): o
                for o in orders
                if o["side"] == "BUY" and o["status"] == "FILLED"
            }
            trades = read(folder / "trades.csv")
            assert len(trades) == len(clocks) == len(starts)
            for t in trades:
                key = t["symbol"], t["entry_time"][:10]
                c = clocks[key]
                v = sell_date(
                    dict(t, stop=starts[key]["stop"]), days, idx, quotes, events
                )
                assert v == (c["signal"], c["why"], c["release"]), (v, c)
            rejects = verify_cash(folder, tag, clocks, log)
            signals = verify_book(folder, k, inp, raw, factors)
            record = book(
                folder, days[-2418:], {s: v[-2418:] for s, v in quotes.items()}, actions
            )
            if tag == "local":
                before = "2019-04-08"
                for name, field in [
                    ("equity_curve", "time"),
                    ("signals", "time"),
                    ("orders", "time"),
                    ("entitlements", "day"),
                ]:
                    left, right = [
                        [
                            r
                            for r in read(run / "accounts" / m / k / (name + ".csv"))
                            if r[field] and r[field][:10] <= before
                        ]
                        for m in ("base", "local")
                    ]
                    assert left == right
            report.append(
                dict(
                    mode=tag,
                    case=k,
                    days=len(log),
                    trades=len(trades),
                    orders=len(orders),
                    buys_verified=len(signals),
                    rejected=rejects,
                    err=record["error"],
                )
            )
            print(report[-1], flush=True)
            del record
    write(run / "audit.csv", report)
    print(
        sum(r["trades"] for r in report),
        sum(r["days"] for r in report),
        fsum(r["orders"] for r in report),
    )


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
