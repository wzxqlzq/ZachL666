"""Independently check baseline signals and reconcile holdings with daily bars."""

from collections import defaultdict
from pathlib import Path
import json
import sys
from math import floor, isclose
import numpy as np
from studies.manage import digest
from vnpy_research.random_control import read
from vnpy_research.reporting import write_csv, write_json


def same(x, y):
    assert isclose(float(x), float(y), abs_tol=1e-7, rel_tol=1e-11), (x, y)


def verify_book(folder, key, inputs, raw, events):
    dates = inputs["days"]
    index = {d: i for i, d in enumerate(dates)}
    quotes = {s: raw[i] for i, s in enumerate(inputs["symbols"])}
    orders = read(folder / "orders.csv")
    signals = read(folder / "signals.csv")
    ledger = read(folder / "entitlements.csv")
    assert all(r["kind"] == "ex" for r in ledger)
    benefits = {(r["symbol"], index[r["day"]]): r for r in ledger}
    equity = {
        r["time"][:10]: float(r["equity"]) for r in read(folder / "equity_curve.csv")
    }
    starts, exits = {}, {}
    for o, sig in zip(orders, signals, strict=True):
        s = o["symbol"]
        assert (
            s == sig["symbol"]
            and o["signal_time"] == sig["time"]
            and sig["side"] == o["side"]
        )
        i = index[sig["time"][:10]]
        px = quotes[s]
        same(equity[dates[i]], sig["equity"])
        same(px[i, 3], sig["price"])
        if sig["side"] == "BUY":
            past = np.flatnonzero(px[:i, 4])[-55:]
            assert len(past) == 55
            bars = px[past, 1:4].copy()
            for j, factor in sorted(events[s].items()):
                if past[0] < j <= i:
                    for k in np.flatnonzero(past < j):
                        bars[k] = [round(float(x) * factor, 10) for x in bars[k]]
            high = max(bars[:, 0])
            same(high, sig["channel"])
            assert px[i, 3] > high
            tr = np.maximum(bars[-20:, 0], bars[-21:-1, 2]) - np.minimum(
                bars[-20:, 1], bars[-21:-1, 2]
            )
            distance = 2 * sum(map(float, tr)) / 20
            same(distance, sig["stop_distance"])
            budget = equity[dates[i]] * 0.01
            same(budget, sig["risk"])
            assert int(sig["requested"]) == floor(budget / distance / 100) * 100
        if o["status"] != "FILLED":
            continue
        j = index[o["time"][:10]]
        assert j > i and not px[i + 1 : j, 4].any()
        buy = o["side"] == "BUY"
        fill = px[j, 0] * (1.0005 if buy else 0.9995)
        same(fill, o["fill_price"])
        same(fill * int(o["filled"]) * 0.0005, o["commission"])
        if buy:
            for d in range(i + 1, j + 1):
                distance *= events[s].get(d, 1.0)
            same(max(0, fill - distance), o["stop"])
            starts[s, j] = o
        else:
            exits[s, j] = (i, sig)
    audit = []
    for t in read(folder / "trades.csv"):
        s = t["symbol"]
        entry = index[t["entry_time"][:10]]
        end = index[t["exit_time"][:10]] if t["exit_time"] else len(dates)
        is_closed = end < len(dates)
        o = starts.pop((s, entry))
        same(o["fill_price"], t["entry_price"])
        shares = int(o["filled"])
        assert shares == int(t["entry_shares"])
        cost = shares * float(o["fill_price"]) + float(o["commission"])
        stop = float(o["stop"])
        dividends = peak = floor_price = 0.0
        best = max(float(t["net_pnl"]), 0.0)
        max_close = -1.0
        basis = float(o["fill_price"])
        trigger = None
        lows = []
        px = quotes[s]
        first = np.flatnonzero(px[:entry, 4])[-20]
        for i in range(first, end):
            if i in events[s]:
                factor = events[s][i]
                lows = [round(x * factor, 10) for x in lows]
                if i > entry:
                    peak, floor_price, stop, basis = [
                        round(x * factor, 10) for x in (peak, floor_price, stop, basis)
                    ]
                    action = benefits.get((s, i))
                    if action:
                        dividends += float(action["dividend"])
                        shares += int(action["shares_added"])
            if not px[i, 4]:
                continue
            high, low, close = map(float, px[i, 1:4])
            if i >= entry:
                max_close = max(max_close, close / basis - 1)
                best = max(best, shares * high * 0.9995 * 0.9995 + dividends - cost)
                peak = max(peak, high)
                floor_price = max(floor_price, peak * 0.90)
                if not trigger:
                    if close <= stop:
                        trigger = i, "fixed_stop", stop
                    elif key in "BD" and close <= floor_price:
                        trigger = i, "percent_trail", floor_price
                    elif key in "AC" and close < min(lows[-20:]):
                        trigger = i, "breakdown", min(lows[-20:])
            lows.append(low)
        if is_closed:
            # Ex-day rights are booked before sale at the open. Do not count
            # any exit-day high or close in the peak or in the exit signal.
            ex_at_open = benefits.get((s, end))
            if ex_at_open:
                dividends += float(ex_at_open["dividend"])
                shares += int(ex_at_open["shares_added"])
            signal_day, signal = exits.pop((s, end))
            assert trigger and trigger[:2] == (signal_day, t["exit_reason"]), (
                key,
                t,
                trigger,
            )
            same(trigger[2], signal["channel"])
        else:
            assert trigger is None
        assert shares == int(t["shares"]) and float(t["rights_cost"]) == 0
        same(dividends, t["dividends"])
        pnl = (
            shares * float(t["last_price"]) * (0.9995 if is_closed else 1)
            + dividends
            - cost
        )
        same(pnl, t["net_pnl"])
        audit.append(
            dict(
                case=key,
                symbol=s,
                entry=dates[entry],
                exit=dates[end] if is_closed else "",
                reason=t["exit_reason"],
                net=float(t["net_pnl"]),
                peak_profit=best,
                peak_close=max_close,
                realized=float(t["return_pct"]) / 100 if is_closed else None,
            )
        )
    assert not starts and not exits
    return audit


def main(run):
    assert __debug__ and run.resolve().parent == Path("results/cn_cross").resolve()
    inputs = json.loads((run / "inputs.json").read_bytes())
    assert digest(run / "bars.npy") == inputs["bar_sha"]
    raw = np.load(run / "bars.npy", mmap_mode="r")
    index = {d: i for i, d in enumerate(inputs["days"])}
    events = defaultdict(dict)
    for row in read(Path(inputs["data"]) / "cn_actions.csv"):
        if row["ex"] in index:
            events[row["symbol"]][index[row["ex"]]] = float(row["multiplier"])
    trades, stats = [], []
    for k in "ABCD":
        rows = verify_book(run / "accounts/base" / k, k, inputs, raw, events)
        trades.extend(rows)
        print("Verified", k, len(rows), flush=True)
        for period, start in [("all", "2017"), ("post", "2022")]:
            closed = [v for v in rows if v["exit"] >= start]
            opened = [v for v in closed if v["entry"] >= start]
            giveback = 1 - sum(max(0, v["net"]) for v in closed) / sum(
                v["peak_profit"] for v in closed
            )
            stats.append(
                dict(
                    case=k,
                    period=period,
                    closed=len(closed),
                    giveback=giveback,
                    entered_closed=len(opened),
                    **{
                        f"peak{limit}": sum(
                            v["peak_close"] >= limit / 100 for v in opened
                        )
                        for limit in (30, 50, 100)
                    },
                    **{
                        f"net{limit}": sum(v["realized"] >= limit / 100 for v in opened)
                        for limit in (30, 50, 100)
                    },
                )
            )
    write_csv(run / "metrics/trade_audit.csv", trades)
    write_csv(run / "metrics/quality.csv", stats)
    write_json(
        run / "audit.json",
        dict(
            trades=len(trades),
            files_verified=len(read(run / "controls.csv")),
            checked=[
                "55-session high",
                "ATR20",
                "1% risk",
                "quantity",
                "fills",
                "fees",
                "stop",
                "first exit",
                "dividends",
                "shares",
                "marked and realized P&L",
            ],
        ),
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
