"""Independently rederive entry, add and exit fills from raw data and revalue signed cash."""

from collections import defaultdict
from decimal import Decimal
from math import floor
from pathlib import Path
import sys
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.validation.round1 import START, rows, save
from studies.cn_trade.validation.audit_round10 import Feed, equal, amt, loss, FEE

SPECS = {
    "Half": (0.005, 0, 0),
    "Quarter": (0.0025, 0, 0),
    "C": (0.005, 0.5, 2),
    "D": (0.0025, 0.5, 2),
    "C3": (0.005, 0.5, 3),
}


def concentration(values):
    vals = sorted(values, reverse=True)
    total = sum(vals)
    if not total:
        return 0.0, 0.0, 0.0
    return total**2 / sum(x * x for x in vals), vals[0] / total, sum(vals[:3]) / total


def audit(run, key, feed, attempts):
    exit_key, group = key.split("_", 1)
    credit = group.endswith("_U")
    risk, step, start = SPECS[group.removesuffix("_U")]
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
                q = cap if credit else min(cap, int(cash / (px * 1.0005) / 100) * 100)
                if q == 0:
                    assert o["status"] == "REJECTED"
                    continue
                paid = px * q
                cash = cash - paid - paid * FEE
                if not credit:
                    cash = max(cash, 0.0)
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
                    q = (
                        p["cap"]
                        if credit
                        else min(p["cap"], int(cash / (px * 1.0005) / 100) * 100)
                    )
                    status = "full" if q == p["cap"] else "partial" if q else "no_cash"
                    if q:
                        equal(r["price"], px)
                        equal(r["commission"], px * q * FEE)
                        p["cost"] += q * px * 1.0005
                        p["qty"] += q
                        p["bought"] += q
                        p["last"] = px
                        p["layer"] += 1
                        if p["layer"] >= start:
                            p["stop"] = max(p["stop"], px - 2 * p["n"])
                        cash = cash - q * px - q * px * FEE
                        if not credit:
                            cash = max(cash, 0.0)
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
        eq = cash + mv + receivable
        assert credit or cash >= 0
        assert eq > 0, (key, day, eq)
        eff, top, top3 = concentration(p["qty"] * p["mark"] for p in pos.values())
        assert eff <= len(pos) + 1e-9
        equal(row["usage_pct"], 100 * mv / eq)
        equal(
            float(row["market_value"])
            + float(row["receivable"])
            - max(-cash, 0)
            + max(0, cash),
            eq,
            0.0001,
        )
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
                market_value=mv,
                receivable=receivable,
                debt=max(-cash, 0),
                effective=eff,
                top1=top,
                top3=top3,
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
                if eq > 0 and c > hi and atr > 0:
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
    equal(START + sum(t["net"] for t in sold), eq, 0.01)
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


def main(run, rule):
    assert rule in ("S0", "F10")
    h, _ = load(run)
    feed = Feed(h)
    attempts = rows(run / "add_attempts.csv")
    assert [a for a in attempts if int(a["shares"])] == rows(run / "add_fills.csv")
    if rule == "S0":
        snap(
            run,
            "validation/audit_round11.py",
            "validation/audit_round10.py",
            "validation/round1.py",
            "validation/test_round11.py",
            "validation/test_round10.py",
            "validation/test_round2.py",
            "validation/replay_round2.py",
        )
    assert (run / "source/validation/audit_round11.py").read_bytes() == Path(
        __file__
    ).read_bytes()
    daily, positions = [], []
    for suffix in ("", "_U"):
        for tag in SPECS:
            name = f"{rule}_{tag}{suffix}"
            d, p = audit(run, name, feed, [r for r in attempts if r["case"] == name])
            daily.extend(d)
            positions.extend(p)
    assert len(daily) == 10 * 2417
    save(run / f"daily_{rule}.csv", daily)
    save(run / f"positions_{rule}.csv", positions)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
