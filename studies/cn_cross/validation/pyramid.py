"""Rebuild every held day, independently price each prefix of the four-layer position."""

import json
from math import floor, fsum
from pathlib import Path
import sys
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.validation.refill import (
    Inputs,
    check,
    dividend,
    bonus,
    verify_cash,
)


def validate_order(
    x,
    mode,
    s,
    entry,
    price,
    stop,
    legs,
    dist,
    capital,
    unit,
    on_list,
    ex,
    prev_nav=None,
):
    assert x["symbol"] == s and x["entry"] == entry and int(x["unit"]) == unit
    assert int(x["layer"]) == len(legs) + 1 <= 4
    check(x["old_stop"], stop)
    check(x["atr"], dist / 2)
    check(x["last"], legs[-1][0])
    q = 0
    if ex:
        why = "ex"
    elif not on_list and mode not in ("freepool", "Ufreepool"):
        why = "left_pool"
    elif price == 0:
        why = "no_quote"
    else:
        fill = price * 1.0005
        check(fill, x["fill"])
        if fill < legs[-1][0] and mode != "O":
            why = "price"
        else:
            next_stop = stop if mode in ("L", "G", "J") else max(stop, fill - dist)
            if mode in ("late", "Ulate") and len(legs) == 1:
                next_stop = stop
            ceiling = unit
            if mode.startswith("cap"):
                pct = int(mode[3:]) / 100
                ceiling = max(
                    0,
                    min(
                        unit,
                        floor(prev_nav * pct / fill / 100) * 100
                        - sum(q for _, q in legs),
                    ),
                )
            if mode == "taper":
                ceiling = int(unit * [1.0, 0.75, 0.5, 0.25][len(legs)] // 100) * 100
            if mode in ("R", "S", "J"):
                prior = fsum(qty * (px - next_stop) for px, qty in legs)
                ceiling = max(
                    0, floor((capital * 0.01 - prior) / (fill - next_stop) / 100) * 100
                )
            assert int(x["risk_qty"]) == ceiling
            q = min(unit, ceiling, int(x["cash_qty"]))
            why = "filled" if q else "cash" if not int(x["cash_qty"]) else "risk"
            if not ceiling and (mode.startswith("cap") or mode == "taper"):
                why = "limit"
            if q:
                if mode == "G":
                    all_legs = legs + [(fill, q)]
                    excess = fsum(n * (p - stop) for p, n in all_legs) - capital * 0.01
                    next_stop = stop + max(excess, 0.0) / sum(n for _, n in all_legs)
                stop = next_stop
                loss = fsum(qty * (px - stop) for px, qty in [*legs, (fill, q)])
                check(x["net_risk"], loss / capital)
                if mode in ("R", "S", "J", "G"):
                    assert loss <= capital * 0.01 + 1.0e-6
    assert x["reason"] == why and int(x["qty"]) == q, (x, why, q)
    check(x["stop"], stop)
    return stop


def audit(folder, mode, k, v, pool, rate, step, holdings=None):
    dates = v.days
    curve = read(folder / "equity_curve.csv")
    assert dates[120:] == [x["time"][:10] for x in curve]
    extras = read(folder / "adds.csv") if (folder / "adds.csv").exists() else []
    buys, sales, count, cash_err = verify_cash(
        folder, mode, v, curve, extras, risk_rate=rate
    )
    attempts = {(x["symbol"], x["signal"]): x for x in extras}
    assert len(attempts) == len(extras)
    close_idx = len(dates) - 1
    snap = v.ix["2021-12-31"]
    daily = np.zeros((len(dates), 5))
    output = []
    ledger = []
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
        capital = float(z["equity"])
        dist = float(z["stop_distance"])
        check(dist, 2 * float(z["atr"]))
        raw = v.px[s]
        events = v.events[s]
        for event in range(v.ix[z["time"][:10]] + 1, a + 1):
            if event in events:
                dist *= float(events[event]["multiplier"])
        check(stop, max(0, unit - dist))
        assert (orig < target) == (order["reason"] in ("cash_limited", "weight_limit"))
        limit = orig if mode == "P" else target
        legs = [(unit, orig)]
        when = [date]
        stops = [stop]
        sizes = [orig]
        paid = [unit * orig * 1.0005]
        income = [0.0]
        waiting = None
        unlocked = True
        signal = None
        top = floor_price = best = 0.0
        mark = basis = unit
        before = [0.0] * 4
        for i in range(a, min(b, close_idx) + 1):
            if i > a and i in events:
                e = events[i]
                assert float(e["rights"]) == 0
                factor = float(e["multiplier"])
                stop, basis, top, floor_price, mark = [
                    round(x * factor, 10) for x in (stop, basis, top, floor_price, mark)
                ]
                for j, n in enumerate(sizes):
                    income[j] += dividend(n, e)
                    sizes[j] += bonus(n, e)
                unlocked = False
            if waiting:
                assert i < b and i > a
                stop = validate_order(
                    waiting,
                    mode,
                    s,
                    date,
                    v.px[s][i, 0],
                    stop,
                    legs,
                    dist,
                    capital,
                    limit,
                    s in pool[i],
                    i in events,
                    float(curve[i - 121]["equity"]),
                )
                qty = int(waiting["qty"])
                if qty:
                    assert unlocked
                    fill = float(waiting["fill"])
                    legs.append((fill, qty))
                    when.append(dates[i])
                    stops.append(stop)
                    sizes.append(sizes[-1] + qty)
                    paid.append(paid[-1] + qty * fill * 1.0005)
                    income.append(0.0)
                waiting = None
            n = sizes[-1]
            if i == b:
                o, sell = sales.pop((s, end))
                assert signal and signal[:2] == (sell["time"][:10], t["exit_reason"])
                check(signal[2], sell["channel"])
                check(t["exit_price"], o["fill_price"])
                assert n == int(o["filled"]) and when[-1] < end
                price = float(o["fill_price"]) * 0.9995
            else:
                if raw[i, 4]:
                    mark = float(raw[i, 3])
                    _, low, _ = v.levels(s, i)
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
                    threshold = legs[-1][0] + step * (dist / 2)
                    if (
                        step
                        and unlocked
                        and not signal
                        and len(legs) < 4
                        and i < close_idx
                        and (s in pool[i] or mode in ("freepool", "Ufreepool"))
                        and mark >= threshold
                    ):
                        waiting = attempts.pop((s, dates[i]))
                        assert waiting["day"] == dates[i + 1]
                        check(waiting["line"], threshold)
                        check(waiting["close"], mark)
                price = mark
                gross = n * mark
                if holdings is not None:
                    holdings[i - 120].append(gross)
                daily[i, 0] += gross
                daily[i, 1] += 1
                daily[i, 2] = max(daily[i, 2], gross)
                daily[i, 4] += n * max(mark - stop, 0.0)
            profit = n * price + income[-1] - paid[-1]
            daily[i, 3] += profit
            if i == snap or (i == b and b < snap):
                prefix = [
                    q * price + credit - cost
                    for q, credit, cost in zip(sizes, income, paid, strict=True)
                ]
                before[: len(legs)] = [
                    x - y for x, y in zip(prefix, [0.0] + prefix[:-1], strict=True)
                ]
        if b < close_idx:
            daily[b + 1 :, 3] += profit
        if not end:
            assert not signal or signal[0] == dates[-1]
        check(profit, t["net_pnl"])
        check(income[-1], t["dividends"])
        check(stop, t["stop"])
        check(paid[-1], float(t["entry_price"]) * int(t["entry_shares"]) * 1.0005)
        assert sizes[-1] == int(t["shares"]) and int(t["entry_shares"]) == sum(
            q for _, q in legs
        )
        prev = 0.0
        post = profit - sum(before)
        parent = dict(
            mode=mode,
            case=k,
            symbol=s,
            entry=date,
            exit=end,
            status=t["status"],
            reason=t["exit_reason"],
        )
        for j, (px, qty) in enumerate(legs):
            value = sizes[j] * price + income[j] - paid[j]
            net = value - prev
            ledger.append(
                dict(
                    **parent,
                    layer=j + 1,
                    day=when[j],
                    qty=qty,
                    fill=px,
                    stop=stops[j],
                    amount=qty * px,
                    profit=net,
                    post=net - before[j],
                )
            )
            prev = value
        output.append(
            dict(
                **parent,
                initial=orig,
                target=target,
                partial=int(orig < target),
                layers=len(legs),
                profit=profit,
                post=post,
                peak=best,
                capital=capital,
                loss=-profit / capital,
                added=sum(q for _, q in legs[1:]),
                add_cost=paid[-1] - paid[0],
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
    assert err < (0.001 if mode.startswith("U") else 1e-5), err
    for group in (output, ledger):
        check(fsum(t["profit"] for t in group), nav[-1] - INITIAL)
        check(fsum(t["post"] for t in group), nav[-1] - nav[snap - 120])
    fills = [r for r in extras if int(r["qty"]) > 0]
    assert len(fills) == len(ledger) - len(output)
    return (
        output,
        ledger,
        dict(
            mode=mode,
            case=k,
            days=len(nav),
            orders=count,
            trades=len(output),
            attempts=len(extras),
            fills=len(fills),
            max_stock=(daily[120:, 2] / nav).max(),
            max_distance=(daily[120:, 4] / nav).max(),
            max_error=err,
            max_risk=max([float(x["net_risk"]) for x in fills] + [0.0]),
            over=sum(float(x["net_risk"]) > 0.0100000001 for x in fills),
            loss1=sum(x["loss"] > 0.01 and x["exit"] != "" for x in output),
            max_loss=max(t["loss"] for t in output if t["exit"]),
            cash=sum(r["reason"] == "cash" for r in extras),
            part=sum(int(r["qty"]) < int(r["unit"]) for r in fills),
            first_small=sum(int(r["initial"]) < int(r["unit"]) for r in fills),
        ),
    )


def run(out, data):
    assert __debug__ and out.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((out / "run.json").read_bytes())["references"]
    )
    meta = json.loads((out / "design.json").read_bytes())
    assert len(read(out / "verified.csv")) == (162 if "G" in meta["policies"] else 84)
    assert meta["plan"] == digest(out / "plan.md")
    v = Inputs(out, data)
    trades = []
    legs = []
    checks = []
    for m, (rate, step) in meta["policies"].items():
        for k, ref in meta["pools"].items():
            t, detail, c = audit(
                out / "accounts" / m / k, m, k, v, v.pools[ref], rate, step
            )
            trades.extend(t)
            legs.extend(detail)
            checks.append(c)
        print(m, len(checks), len(trades), len(legs), flush=True)
    dest = out / "audit"
    dest.mkdir()
    for name, rows in (("trades", trades), ("legs", legs), ("checks", checks)):
        write(dest / (name + ".csv"), rows)
    print(
        {
            f: sum(c[f] for c in checks)
            for f in ("days", "trades", "orders", "fills", "attempts")
        }
    )
    print(max(c["max_error"] for c in checks))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
