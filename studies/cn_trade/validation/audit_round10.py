"""Replay daily raw OHLC and the frozen weekly lists without the strategy or broker."""

from bisect import bisect_left
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from math import floor
from pathlib import Path
import sys
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.validation.round1 import REF, START, rows, save

SPECS = {
    "A": (0.01, 0, False),
    "Half": (0.005, 0, False),
    "C_flat": (0.005, 0.5, False),
    "C": (0.005, 0.5, True),
    "B": (0.01, 0.5, True),
    "D": (0.0025, 0.5, True),
    "E": (0.005, 1, True),
}
FEE = 0.0005


def equal(x, y, tol=1e-5):
    assert abs(float(x) - float(y)) < tol, (x, y)


def amt(n, x):
    return float((n * Decimal(str(x))).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def loss(p):
    return max(0, p["cost"] - p["div"] - p["qty"] * p["stop"] * (1 - FEE) ** 2)


class Feed:
    def __init__(self, h):
        self.dates = sorted(h.sessions)
        self.idx = {d: i for i, d in enumerate(self.dates)}
        self.raw = {s: v.rows for s, v in h.daily.items()}
        self.available = {s: sorted(v) for s, v in self.raw.items()}
        self.events = defaultdict(list)
        self.subscribe = defaultdict(list)
        for d in sorted(h.actions):
            for a in h.actions[d]:
                self.events[a.symbol].append(a)
                if a.subscribe:
                    self.subscribe[a.subscribe].append(a)
        self.week = {
            date.fromisoformat(r["effective"]): set(r["symbols"].split(","))
            for r in rows(REF / "selections.csv")
        }
        self.h = h
        self.levels = lru_cache(maxsize=60000)(self.levels)

    def levels(self, s, d):
        days = self.available[s]
        j = bisect_left(days, d)
        assert days[j] == d
        if j < 55:
            return None
        hist = [list(self.raw[s][x][1:4]) for x in days[j - 55 : j]]
        for a in self.events[s]:
            if days[j - 55] < a.ex <= d:
                for i in range(bisect_left(days, a.ex) - (j - 55)):
                    hist[i] = [round(v * a.multiplier, 10) for v in hist[i]]
        tr = [
            max(b[0], a[2]) - min(b[1], a[2])
            for a, b in zip(hist[-21:-1], hist[-20:], strict=True)
        ]
        return max(x[0] for x in hist), min(x[1] for x in hist[-20:]), sum(tr) / 20

    def follow(self, s, d):
        start = self.idx[d] + 1
        days = self.dates[start : start + 20]
        q = self.raw[s]
        if len(days) < 20 or days[-1] not in q:
            return None
        price = q[d][0]
        rates = []
        for x in days:
            for a in self.h.actions.get(x, []):
                if a.symbol == s:
                    price = round(price * a.multiplier, 10)
            if x in q:
                rates.append(q[x][3] / price - 1)
        return max(rates)


def audit(run, key, feed, attempts):
    exit_key, group = key.split("_", 1)
    risk, step, raise_line = SPECS[group]
    src = run / "accounts" / key
    cash = float(START)
    receivable = 0.0
    pos = {}
    wait = {}
    stack = {}
    due = defaultdict(list)
    prepaid = {}
    sold = []
    daily = []
    trades = {(x["symbol"], x["entry_time"][:10]): x for x in rows(src / "trades.csv")}
    records = rows(src / "orders.csv")
    signals = rows(src / "signals.csv")
    assert len(records) == len(signals)
    orders = {
        (r["symbol"], r["signal_time"][:10]): (r, t)
        for r, t in zip(records, signals, strict=True)
    }
    assert len(records) == len(orders)
    adds = {(r["symbol"], r["signal"]): r for r in attempts}
    assert len(adds) == len(attempts)
    ended = set()
    max_error = 0.0

    def close(s, p, d, price, reason):
        z = trades.pop((s, str(p["entry"])))
        assert (
            z["exit_time"][:10] == (str(d) if d else "") and z["exit_reason"] == reason
        )
        if d:
            equal(price, z["exit_price"])
        assert int(z["shares"]) == p["qty"] and int(z["entry_shares"]) == p["bought"]
        equal(z["stop"], p["stop"])
        equal(z["dividends"], p["div"])
        profit = p["qty"] * price * (1 - FEE if d else 1) + p["div"] - p["cost"]
        equal(z["net_pnl"], profit)
        equal(z["return_pct"], profit * 100 / p["cost"])
        after = feed.follow(s, d) if d and profit > 0 else None
        peak = max(0, p["peak_profit"], profit) if d else p["peak_profit"]
        sold.append(
            dict(
                case=key,
                symbol=s,
                entry=p["entry"],
                exit=d,
                reason=reason,
                layers=p["layer"],
                first_requested=p["cap"],
                first_filled=p["first"],
                n=p["n"],
                shares=p["qty"],
                cost=p["cost"],
                blocked=p["blocked"],
                net=profit,
                ret=profit / p["cost"],
                risk_base=p["eq"],
                loss_on_equity=max(-profit, 0) / p["eq"],
                max_risk=p["max_loss"] / p["eq"],
                peak30=p["high30"],
                close30=p["close30"],
                peak_profit=peak,
                entry_return=price / p["basis"] - 1,
                post_max=after,
                early=int(after >= 0.1 - 1e-12) if after is not None else None,
                raised_exit=reason == "fixed_stop" and p["raised_hit"],
                stop=p["stop"],
                original_stop=p["original"],
            )
        )

    h = feed.h
    for day, row in zip(feed.dates, rows(src / "equity_curve.csv"), strict=True):
        assert row["time"][:10] == str(day)
        if day in feed.week:
            pool = feed.week[day] - ended
            for s, (o, _, _) in list(wait.items()):
                if o["side"] == "BUY" and s not in pool:
                    assert o["reason"] == "left_pool" and o["time"][:10] == str(day)
                    del wait[s]
        for d in sorted(list(due)):
            if d <= day:
                for value in due.pop(d):
                    cash += value
                    receivable -= value
        for a in feed.subscribe.get(day, ()):
            p = pos.get(a.symbol)
            if p and p["entry"] <= a.record:
                q = int(Decimal(str(a.rights)) * p["qty"])
                fee = amt(q, a.price)
                if q > 0 and cash >= fee:
                    cash -= fee
                    receivable += fee
                    prepaid[a] = (q, fee)
        for a in h.actions.get(day, ()):
            s = a.symbol
            if s in pos:
                p = pos[s]
                p["blocked"] = True
                if p["entry"] <= a.record:
                    q, cost = prepaid.pop(a, (0, 0.0))
                    receivable -= cost
                    p["cost"] += cost
                    dividend = amt(p["qty"], a.cash)
                    p["div"] += dividend
                    if a.payment and a.payment > day:
                        due[a.payment].append(dividend)
                        receivable += dividend
                    else:
                        cash += dividend
                    q += int(
                        p["qty"] * (Decimal(str(a.bonus)) + Decimal(str(a.transfer)))
                    )
                    p["qty"] += q
                    if q and a.listing:
                        p["lock"] = max(a.listing, p["lock"])
                    for fld in ("mark", "stop", "original", "basis", "high", "floor"):
                        p[fld] = round(p[fld] * a.multiplier, 10)
            if s in wait and wait[s][0]["side"] == "BUY":
                wait[s][2] *= a.multiplier
        for s in h.terminals.get(day, set()):
            ended.add(s)
            pool.discard(s)
            if s in wait:
                assert wait.pop(s)[0]["reason"] == "terminal"
        assert not pos.keys() & h.settlements.get(day, {}).keys()
        bars = {
            s: feed.raw[s][day]
            for s in (pool | pos.keys()) - ended
            if day in feed.raw[s]
        }
        for s in sorted(list(wait), key=lambda x: (wait[x][0]["side"] == "BUY", x)):
            o, t, dist = wait[s]
            if s not in bars or (s in pos and pos[s]["lock"] > day):
                continue
            assert o["time"][:10] == str(day)
            del wait[s]
            op = bars[s][0]
            equal(o["open_price"], op)
            if o["side"] == "SELL":
                p = pos.pop(s)
                px = op * 0.9995
                q = p["qty"]
                cash += q * px - q * px * FEE
                close(s, p, day, px, t["reason"])
            else:
                px = op * 1.0005
                cap = floor(float(t["risk"]) / dist / 100) * 100
                assert int(o["requested"]) == cap
                q = min(cap, int(cash / (px * 1.0005) / 100) * 100)
                if q == 0:
                    assert o["status"] == "REJECTED"
                    continue
                paid = px * q
                cash = max(0.0, cash - paid - paid * FEE)
                stop = max(0, px - dist)
                equal(o["stop"], stop)
                pos[s] = dict(
                    entry=day,
                    qty=q,
                    bought=q,
                    cost=paid * (1 + FEE),
                    div=0.0,
                    eq=float(t["equity"]),
                    cap=cap,
                    n=dist / 2,
                    first=q,
                    last=px,
                    layer=1,
                    blocked=False,
                    lock=day,
                    stop=stop,
                    original=stop,
                    basis=px,
                    mark=px,
                    high=0.0,
                    floor=0.0,
                    peak_profit=0.0,
                    high30=False,
                    close30=False,
                    raised_hit=False,
                    max_loss=0.0,
                )
            assert o["status"] == "FILLED" and q == int(o["filled"])
            equal(o["fill_price"], px)
            equal(o["commission"], q * px * FEE)
        for s, r in sorted(stack.items()):
            p = pos[s]
            assert (
                r["date"] == str(day)
                and r["entry"] == str(p["entry"])
                and int(r["layer"]) == p["layer"] + 1
            )
            equal(r["cash_before"], cash)
            equal(r["stop_before"], p["stop"])
            q = 0
            if p["blocked"]:
                status = "ex"
            elif s not in pool:
                status = "left_pool"
            elif s not in bars:
                status = "no_quote"
            else:
                px = bars[s][0] * 1.0005
                if px < p["last"]:
                    status = "gap_down"
                else:
                    q = min(p["cap"], int(cash / (px * 1.0005) / 100) * 100)
                    status = "full" if q == p["cap"] else "partial" if q else "no_cash"
                    if q:
                        equal(r["price"], px)
                        equal(r["commission"], px * q * FEE)
                        p["cost"] += q * px * 1.0005
                        p["qty"] += q
                        p["bought"] += q
                        p["last"] = px
                        p["layer"] += 1
                        if raise_line:
                            p["stop"] = max(p["stop"], px - 2 * p["n"])
                        cash = max(0.0, cash - q * px - q * px * FEE)
            assert r["status"] == status and int(r["shares"]) == q, (
                key,
                r,
                day,
                status,
                q,
            )
            equal(r["stop_after"], p["stop"])
            equal(r["cash_after"], cash)
        stack.clear()
        for s, p in pos.items():
            if s in bars:
                _, hi, _, c, _ = bars[s]
                p["mark"] = c
                p["high"] = max(hi, p["high"])
                p["floor"] = max(0.9 * p["high"], p["floor"])
                p["high30"] |= hi >= round(1.3 * p["basis"], 10)
                p["close30"] |= c >= round(1.3 * p["basis"], 10)
                p["peak_profit"] = max(
                    p["peak_profit"], hi * p["qty"] * 0.9995**2 + p["div"] - p["cost"]
                )
            p["max_loss"] = max(loss(p), p["max_loss"])
        mv = sum(p["qty"] * p["mark"] for p in pos.values())
        eq = cash + receivable + mv
        for field, value in (
            ("cash", cash),
            ("receivable", receivable),
            ("equity", eq),
            ("market_value", mv),
            ("positions", len(pos)),
        ):
            max_error = max(max_error, abs(float(row[field]) - value))
            equal(row[field], value, 0.0001)
        risk_amount = sum(loss(p) for p in pos.values())
        from_mark = sum(
            p["qty"] * max(0, p["mark"] - p["stop"] * 0.9995**2) for p in pos.values()
        )
        daily.append(
            dict(
                case=key,
                date=day,
                equity=eq,
                cash=cash,
                usage=mv / eq,
                positions=len(pos),
                risk=risk_amount / eq,
                to_stop=from_mark / eq,
                single=max((loss(p) / eq for p in pos.values()), default=0),
                weight=max(
                    (p["mark"] * p["qty"] / eq for p in pos.values()), default=0
                ),
            )
        )
        for s, bar in bars.items():
            if s in wait or (s not in pool and s not in pos):
                continue
            lv = feed.levels(s, day)
            if not lv:
                continue
            hi, lo, atr = lv
            c = bar[3]
            p = pos.get(s)
            why = None
            if not p:
                if c > hi and atr > 0:
                    why, threshold = "breakout", hi
            elif c <= p["stop"]:
                why, threshold = "fixed_stop", p["stop"]
                p["raised_hit"] = c > p["original"] and not (
                    c < lo if exit_key == "S0" else c <= p["floor"]
                )
            elif exit_key == "S0" and c < lo:
                why, threshold = "breakdown", lo
            elif exit_key == "F10" and c <= p["floor"]:
                why, threshold = "percent_trail", p["floor"]
            elif (
                step
                and s in pool
                and not p["blocked"]
                and p["layer"] < 4
                and c >= p["last"] + step * p["n"]
            ):
                r = adds.pop((s, str(day)))
                equal(r["N"], p["n"])
                equal(r["prev_price"], p["last"])
                equal(r["close"], c)
                equal(r["trigger"], p["last"] + step * p["n"])
                assert (
                    int(r["requested"]) == p["cap"]
                    and int(r["first_filled"]) == p["first"]
                )
                stack[s] = r
            if why:
                o, t = orders.pop((s, str(day)))
                assert (o["signal_time"], s, why) == (
                    t["time"],
                    t["symbol"],
                    t["reason"],
                )
                assert o["side"] == t["side"] == ("BUY" if not p else "SELL")
                equal(t["atr"], atr, 1e-9)
                equal(t["channel"], threshold, 1e-9)
                equal(t["price"], c)
                equal(t["equity"], eq, 0.0001)
                if not p:
                    equal(t["risk"], eq * risk)
                    equal(t["stop_distance"], 2 * atr, 1e-9)
                    assert (
                        int(t["requested"])
                        == floor(float(t["risk"]) / (2 * atr) / 100) * 100
                    )
                wait[s] = [o, t, 2 * atr]
    for s, p in pos.items():
        close(s, p, None, p["mark"], "")
    assert all(o["status"] == "EXPIRED" for o, _, _ in wait.values())
    assert all(x["status"] == "expired" for x in stack.values())
    assert not orders and not adds and not trades
    equal(START + sum(t["net"] for t in sold), eq, 0.0001)
    print(
        key,
        len(sold),
        "positions",
        len(attempts),
        "attempts, maximum daily error",
        max_error,
        flush=True,
    )
    return daily, sold


def main(run):
    h, _ = load(run)
    feed = Feed(h)
    attempts = rows(run / "add_attempts.csv")
    assert [x for x in attempts if int(x["shares"])] == rows(run / "add_fills.csv")
    daily = []
    trades = []
    for exit_key in ("S0", "F10"):
        for group in SPECS:
            key = exit_key + "_" + group
            d, s = audit(run, key, feed, [r for r in attempts if r["case"] == key])
            daily += d
            trades += s
    assert len(daily) == 14 * 2417
    snap(
        run,
        "validation/audit_round10.py",
        "validation/test_round10.py",
        "validation/test_round2.py",
        "validation/round1.py",
        "validation/replay_round2.py",
    )
    save(run / "daily.csv", daily)
    save(run / "positions.csv", trades)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
