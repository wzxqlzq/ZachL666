"""Rebuild dates, quote-based decisions, cash, lots and P&L independently from ledgers."""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from functools import cache
import json
from math import floor, fsum
from pathlib import Path
import sys
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.replay import REF, ROOT


def check(a, b):
    assert abs(float(a) - float(b)) < 1e-5, (a, b)


def dividend(n, r):
    return float(
        (Decimal(r["cash"]) * n).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    )


def bonus(n, r):
    return int(n * (Decimal(r["bonus"]) + Decimal(r["transfer"])))


class Inputs:
    def __init__(self, run, data):
        inp = json.loads((run / "inputs.json").read_bytes())
        assert (
            data == Path(inp["data"])
            and digest(data / "manifest.json") == inp["manifest"]
        )
        assert digest(run / "bars.npy") == inp["bar_sha"]
        raw = np.load(run / "bars.npy", mmap_mode="r")
        self.days = inp["days"]
        self.ix = {d: i for i, d in enumerate(self.days)}
        self.px = {s: raw[i] for i, s in enumerate(inp["symbols"])}
        self.events = defaultdict(dict)
        for r in read(data / "cn_actions.csv"):
            if r["ex"] in self.ix and r["symbol"] in self.px:
                self.events[r["symbol"]][self.ix[r["ex"]]] = r
        self.pools = {}
        for k, sha in inp["schedules"].items():
            p = REF / k / ("TW8.csv" if k == "tw_v1" else "selections.csv")
            assert digest(p) == sha
            picks = {r["effective"]: set(r["symbols"].split(",")) for r in read(p)}
            assert len(picks) == 510
            week = set()
            stages = []
            for d in self.days:
                week = picks.get(d, week)
                stages.append(week)
            self.pools[k] = stages

        self.levels = cache(self.levels)

    def levels(self, s, i):
        raw = self.px[s]
        days = np.flatnonzero(raw[:i, 4])[-55:]
        assert len(days) == 55
        prices = raw[days, 1:4].copy()
        for j, e in sorted(self.events[s].items()):
            if days[0] < j <= i:
                for q in np.flatnonzero(days < j):
                    prices[q] = [
                        round(float(x) * float(e["multiplier"]), 10) for x in prices[q]
                    ]
        hi, lo, c = prices.T
        tr = np.maximum(hi[-20:], c[-21:-1]) - np.minimum(lo[-20:], c[-21:-1])
        return float(hi.max()), float(lo[-20:].min()), sum(map(float, tr)) / 20


def verify_cash(folder, mode, v, curve, extras, *, risk_rate=0.01):
    credit = mode.startswith("U")
    # Different floating point operation order on multi-billion CNY balances.
    cash_tol = 0.001 if credit else 1e-5
    limit = {"cap20": 0.2, "cap30": 0.3, "cap40": 0.4}.get(mode)
    ranked = mode in ("rank", "both")
    if ranked:
        key = "R4_long" if folder.name in "CD" else "TW8"
        ordered = {
            r["week"]: r["ordered"].split(",")
            for r in read(REF / "ranking_v1/base_weekly.csv")
            if r["key"] == key
        }
        effective = {}
        for day in v.days[120:]:
            if day in ordered:
                active = ordered[day]
            effective[day] = active

    def sequence(item):
        kind, name, order = item
        if ranked and kind == 2:
            return kind, effective[order["signal_time"][:10]].index(name), name
        return kind, 0, name

    orders = read(folder / "orders.csv")
    signup = read(folder / "signals.csv")
    flow = defaultdict(list)
    initial = {}
    sales = {}
    equity = {r["time"][:10]: float(r["equity"]) for r in curve}
    for o, z in zip(orders, signup, strict=True):
        s = o["symbol"]
        d = o["time"][:10]
        sig = o["signal_time"][:10]
        assert (
            z["time"] == o["signal_time"]
            and z["symbol"] == s
            and z["side"] == o["side"]
        )
        i = v.ix[sig]
        check(z["price"], v.px[s][i, 3])
        check(z["equity"], equity[sig])
        if z["side"] == "BUY":
            high, _, atr = v.levels(s, i)
            assert float(z["price"]) > high
            check(z["channel"], high)
            check(z["atr"], atr)
            check(z["risk"], equity[sig] * risk_rate)
            assert (
                int(z["requested"]) == floor(float(z["risk"]) / (2 * atr) / 100) * 100
            )
        if o["status"] not in ("REJECTED", "FILLED"):
            continue
        j = v.ix[d]
        assert j > i and not v.px[s][i + 1 : j, 4].any()
        check(o["open_price"], v.px[s][j, 0])
        flow[d].append((0 if o["side"] == "SELL" else 2, s, o))
        if o["status"] == "FILLED":
            group = initial if o["side"] == "BUY" else sales
            group[s, d] = o, z
    for r in extras:
        flow[r["day"]].append((1 if mode == "first" else 3, r["symbol"], r))
    cash = INITIAL
    credits = defaultdict(float)
    benefits = read(folder / "entitlements.csv")
    for r in benefits:
        assert r["kind"] == "ex"
        credits[r["day"]] += float(r["cash_change"])
    errs = []
    prev = INITIAL
    for x in curve:
        d = x["time"][:10]
        cash += credits[d]
        for kind, s, o in sorted(flow[d], key=sequence):
            op = v.px[s][v.ix[d], 0]
            if kind in (1, 3):
                assert abs(cash - float(o["cash"])) < cash_tol
                if o["reason"] in ("left_pool", "no_quote", "price", "ex"):
                    assert int(o["qty"]) == 0
                    continue
                fill = op * 1.0005
                check(o["fill"], fill)
                paid = int(o["qty"]) * fill
                check(o["fee"], paid * 0.0005)
                assert int(o["cash_qty"]) == (
                    int(o["unit"])
                    if credit
                    else floor(cash / (fill * 1.0005) / 100) * 100
                )
                cash -= paid * 1.0005
            else:
                n = int(o["filled"])
                fill = op * (1.0005 if kind else 0.9995)
                if kind:
                    requested = int(o["requested"])
                    expected = (
                        requested
                        if credit
                        else min(requested, floor(cash / (fill * 1.0005) / 100) * 100)
                    )
                    if limit:
                        expected = min(expected, floor(prev * limit / fill / 100) * 100)
                    assert n == expected, (d, s, o, cash)
                if n:
                    check(fill, o["fill_price"])
                    check(n * fill * 0.0005, o["commission"])
                cash += n * fill * (-1.0005 if kind else 0.9995)
            assert credit or cash >= -1e-5
        errs.append(abs(cash - float(x["cash"])))
        prev = float(x["equity"])
    assert max(errs) < cash_tol
    return initial, sales, len(orders), max(errs)


def validate_add(o, x, raw, i, pool, events):
    when = i + 1
    price = float(o["fill_price"])
    qty = int(o["filled"])
    target = int(o["requested"])
    s = o["symbol"]
    stop = float(o["stop"])
    check(x["first_price"], price)
    check(x["stop"], stop)
    assert (
        x["entry"] == o["time"][:10]
        and qty == int(x["initial"])
        and target == int(x["target"])
    )
    assert target > qty and o["reason"] == "cash_limited"
    if when in events:
        why = "ex"
    elif s not in pool[when]:
        why = "left_pool"
    elif raw[when, 4] == 0:
        why = "no_quote"
    elif raw[when, 0] * 1.0005 < price:
        why = "price"
    else:
        room = max(0.0, float(x["budget"]) - qty * (price - stop))
        check(room, x["capacity"])
        per = float(x["fill"]) - stop
        risk_qty = floor(room / per / 100) * 100
        assert int(x["risk_qty"]) == risk_qty
        added = min(target - qty, int(x["cash_qty"]), risk_qty)
        assert added == int(x["qty"]) and added * per <= room + 1e-6
        why = "filled" if added else "risk" if risk_qty == 0 else "cash"
    assert why == x["reason"]


def audit(folder, mode, k, v, pool, *, omit=None):
    dates = v.days
    curve = read(folder / "equity_curve.csv")
    assert dates[120:] == [x["time"][:10] for x in curve]
    extras = read(folder / "refills.csv") if (folder / "refills.csv").exists() else []
    buys, sales, count, cash_err = verify_cash(folder, mode, v, curve, extras)
    attempts = {(x["symbol"], x["signal"]): x for x in extras}
    assert len(attempts) == len(extras)
    close_idx = len(dates) - 1
    snap = v.ix["2021-12-31"]
    daily = np.zeros((len(dates), 5))
    output = []
    for t in read(folder / "trades.csv"):
        s = t["symbol"]
        date = t["entry_time"][:10]
        end = t["exit_time"][:10]
        a = v.ix[date]
        b = v.ix[end] if end else len(dates)
        assert a < b
        order, z = buys.pop((s, date))
        assert s in pool[a]
        stop = float(order["stop"])
        unit = float(order["fill_price"])
        orig = int(order["filled"])
        target = int(order["requested"])
        budget = float(z["risk"])
        dist = float(z["stop_distance"])
        raw = v.px[s]
        events = v.events[s]
        for event in range(v.ix[z["time"][:10]] + 1, a + 1):
            if event in events:
                dist *= float(events[event]["multiplier"])
        check(stop, max(0, unit - dist))
        eligible = orig < target
        assert eligible == (order["reason"] == "cash_limited")
        capital = unit * orig * 1.0005
        buy_value = unit * orig
        n = n0 = orig
        added = 0
        add_day = ""
        add_price = add_cost = 0.0
        waiting = None
        unlocked = True
        signal = None
        dividend_all = dividend_first = top = floor_price = 0.0
        at_start = extra_start = 0.0
        attempts_n = 0
        best = 0.0
        mark = unit
        basis = unit
        for i in range(a, min(b, close_idx) + 1):
            if i > a and i in events:
                e = events[i]
                assert float(e["rights"]) == 0
                factor = float(e["multiplier"])
                stop, basis, top, floor_price, mark = [
                    round(x * factor, 10) for x in (stop, basis, top, floor_price, mark)
                ]
                dividend_all += dividend(n, e)
                dividend_first += dividend(n0, e)
                n += bonus(n, e)
                n0 += bonus(n0, e)
                unlocked = False
            if waiting:
                if int(waiting["qty"]) > 0:
                    assert i > a and i < b and unlocked
                    added = int(waiting["qty"])
                    add_day = dates[i]
                    add_price = float(waiting["fill"])
                    add_cost = added * add_price * 1.0005
                    n += added
                waiting = None
            if i == b:
                o, sell = sales.pop((s, end))
                assert signal and signal[:2] == (sell["time"][:10], t["exit_reason"])
                check(signal[2], sell["channel"])
                check(t["exit_price"], o["fill_price"])
                assert n == int(o["filled"])
                price = float(o["fill_price"]) * 0.9995
                gross_value = 0.0
            else:
                if raw[i, 4]:
                    mark = float(raw[i, 3])
                    high, low, _ = v.levels(s, i)
                    top = max(top, float(raw[i, 1]))
                    floor_price = max(floor_price, 0.9 * top)
                    best = max(best, mark / basis - 1)
                    if not signal:
                        if mark <= stop:
                            signal = dates[i], "fixed_stop", stop
                        elif k in "BDF" and mark <= floor_price:
                            signal = dates[i], "percent_trail", floor_price
                        elif k in "ACE" and mark < low:
                            signal = dates[i], "breakdown", low
                    if (
                        mode not in ("base", "rank")
                        and (s, date) != omit
                        and not (
                            mode == "skip" and (s, date) == ("600025.SSE", "2023-09-15")
                        )
                        and not signal
                        and i < close_idx
                        and not added
                        and unlocked
                        and eligible
                        and s in pool[i]
                        and mark >= unit
                        and (mode == "ready" or mark > high)
                    ):
                        waiting = attempts.pop((s, dates[i]))
                        assert waiting["day"] == dates[i + 1]
                        check(waiting["budget"], budget)
                        check(waiting["high"], high)
                        check(waiting["close"], mark)
                        validate_add(order, waiting, raw, i, pool, events)
                        attempts_n += 1
                price = mark
                gross_value = n * mark
                daily[i, 0] += gross_value
                daily[i, 1] += 1
                daily[i, 2] = max(daily[i, 2], gross_value)
                daily[i, 4] += n * max(mark - stop, 0)
            profit = n * price + dividend_all - capital - add_cost
            first = n0 * price + dividend_first - capital
            extra = profit - first
            if i == snap:
                at_start = profit
                extra_start = extra
            daily[i, 3] += profit
        if b < close_idx:
            daily[b + 1 :, 3] += profit
        if b <= snap:
            at_start = profit
            extra_start = extra
        if not end:
            assert not signal or signal[0] == dates[-1]
        check(profit, t["net_pnl"])
        check(dividend_all, t["dividends"])
        check(stop, t["stop"])
        check(
            buy_value + added * add_price,
            float(t["entry_price"]) * int(t["entry_shares"]),
        )
        assert n == int(t["shares"]) and int(t["entry_shares"]) == orig + added
        output.append(
            dict(
                mode=mode,
                case=k,
                symbol=s,
                entry=date,
                exit=end,
                reason=t["exit_reason"],
                status=t["status"],
                target=target,
                initial=orig,
                partial=int(eligible),
                first_px=unit,
                budget=budget,
                stop=float(order["stop"]),
                attempts=attempts_n,
                add_day=add_day,
                added=added,
                add_price=add_price,
                cost=add_cost,
                fraction0=orig / target,
                fraction1=(orig + added) / target,
                peak=best,
                risk_used=(
                    (unit - float(order["stop"])) * orig
                    + (add_price - float(order["stop"])) * added
                )
                / budget,
                profit=profit,
                extra=extra,
                first=first,
                profit_post=profit - at_start,
                extra_post=extra - extra_start,
                first_post=first - at_start + extra_start,
            )
        )
    assert not buys and not sales and not attempts
    nav = np.array([float(r["equity"]) for r in curve])
    mv = np.array([float(r["market_value"]) for r in curve])
    assert list(daily[120:, 1]) == [int(r["positions"]) for r in curve]
    err = max(
        abs(nav - INITIAL - daily[120:, 3]).max(),
        abs(mv - daily[120:, 0]).max(),
        cash_err,
    )
    assert err < 1.0e-5, err
    check(fsum(t["profit_post"] for t in output), nav[-1] - nav[snap - 120])
    return output, dict(
        mode=mode,
        case=k,
        days=len(nav),
        orders=count,
        trades=len(output),
        attempts=len(extras),
        fills=sum(r["added"] > 0 for r in output),
        max_stock=(daily[120:, 2] / nav).max(),
        max_distance=(daily[120:, 4] / nav).max(),
        avg_distance=(daily[120:, 4] / nav).mean(),
        distance_day=dates[120 + int(np.argmax(daily[120:, 4] / nav))],
        worst5=float(np.min(nav[4:] / np.r_[INITIAL, nav[:-5]] - 1)),
        worst20=float(np.min(nav[19:] / np.r_[INITIAL, nav[:-20]] - 1)),
        max_error=err,
    )


def main(run, data):
    assert __debug__ and run.resolve().parent == ROOT.resolve()
    assert json.loads((run / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    assert len(read(run / "verified.csv")) == 29
    design = json.loads((run / "design.json").read_bytes())
    v = Inputs(run, data)
    trades = []
    checks = []
    for mode in design["policies"]:
        for k, ref in design["pools"].items():
            if k not in design.get("scope", {}).get(mode, "ABCDEF"):
                continue
            folder = run / "accounts" / mode / k
            rows, info = audit(folder, mode, k, v, v.pools[ref])
            trades.extend(rows)
            checks.append(info)
            print(mode, k, len(rows), info["fills"], info["max_error"], flush=True)
    dest = run / "audit"
    dest.mkdir()
    write(dest / "trades.csv", trades)
    write(dest / "checks.csv", checks)
    print(
        len(trades), sum(r["attempts"] for r in checks), sum(r["fills"] for r in checks)
    )


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
