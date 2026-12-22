"""Independent reconstruction of the two limits, prior equity and four layers."""

from collections import defaultdict
from math import floor, fsum

import numpy as np

from studies.cn_cross.experiments.drawdown import INITIAL, read
from studies.cn_cross.validation.refill import Inputs, bonus, check, dividend


def _lots(amount, price):
    return floor(amount / price / 100) * 100


def _budget(spec, capital, prev):
    return min(prev, capital) if spec["anchor"] else prev


def ceiling(spec, j, capital, prev, px, dist, held):
    """Maximum shares allowed by the strategy, before cash and first-order quantity."""
    amount = _budget(spec, capital, prev)
    assert 0 <= j < 4 and min(amount, px, dist) > 0
    risk = _lots(amount * spec["risks"][j], dist)
    fund = _lots(amount * spec["caps"][j], px)
    limit = min(risk, fund)
    if spec["stock"]:
        # The stock-level limit always uses last close even on anchored paths.
        room = _lots(prev * spec["stock"], px) - held
        limit = min(limit, max(room, 0))
    return limit


def exposure(spec, j, capital, prev, px, dist, qty, held):
    """Audit executed exposure independently of lot rounding and log both ratios."""
    amount = _budget(spec, capital, prev)
    assert qty > 0 and qty % 100 == 0
    risk, fund = spec["risks"][j], spec["caps"][j]
    ruse = dist * qty / amount
    fuse = px * qty / amount
    assert ruse <= risk + 1e-12 and fuse <= fund + 1e-12
    if spec["stock"]:
        assert px * (held + qty) / prev <= spec["stock"] + 1e-12
    return dict(
        budget=amount,
        atrp=dist / 2 / px,
        ruse=ruse,
        fuse=fuse,
        binding="risk" if risk * px <= fund * dist else "fund",
        natr=dist / 2,
    )


def verify_cash(folder, v: Inputs, curve, extras, *, risk_rate, spec):
    """Reprice sales, initial orders and subsequent buys in execution order."""
    assert len(spec["risks"]) == len(spec["caps"]) == 4
    check(spec["risks"][0], risk_rate)
    orders = read(folder / "orders.csv")
    signals = read(folder / "signals.csv")
    flow = defaultdict(list)
    initial = {}
    sales = {}
    equity = {r["time"][:10]: float(r["equity"]) for r in curve}
    for o, z in zip(orders, signals, strict=True):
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
        buy = z["side"] == "BUY"
        if buy:
            high, _, atr = v.levels(s, i)
            assert float(z["price"]) > high
            check(z["channel"], high)
            check(z["atr"], atr)
            check(z["stop_distance"], 2 * atr)
            check(z["risk"], equity[sig] * risk_rate)
            assert int(z["requested"]) == _lots(float(z["risk"]), 2 * atr)
        if o["status"] not in ("REJECTED", "FILLED"):
            continue
        j = v.ix[d]
        assert j > i and not v.px[s][i + 1 : j, 4].any()
        check(o["open_price"], v.px[s][j, 0])
        dist = None
        if buy:
            # An action between order submission and execution rebases N.
            dist = float(z["stop_distance"])
            for tick in range(i + 1, j + 1):
                if tick in v.events[s]:
                    dist *= float(v.events[s][tick]["multiplier"])
            assert int(o["requested"]) == _lots(float(z["risk"]), dist)
        flow[d].append((1 if buy else 0, s, o, dist))
        if o["status"] == "FILLED":
            group = initial if buy else sales
            assert (s, d) not in group
            group[s, d] = o, z
    for r in extras:
        flow[r["day"]].append((2, r["symbol"], r, None))
    cash = INITIAL
    credits = defaultdict(float)
    if (folder / "entitlements.csv").exists():
        for r in read(folder / "entitlements.csv"):
            assert r["kind"] == "ex"
            credits[r["day"]] += float(r["cash_change"])
    errs = []
    prev = INITIAL
    for x in curve:
        d = x["time"][:10]
        cash += credits[d]
        for kind, s, o, dist in sorted(flow[d], key=lambda y: y[:2]):
            op = v.px[s][v.ix[d], 0]
            fill = op * (1.0005 if kind else 0.9995)
            if kind == 2:
                check(cash, o["cash"])
                if o["reason"] in ("left_pool", "no_quote", "price", "ex"):
                    assert int(o["qty"]) == 0
                    check(o["fee"], 0)
                    continue
                check(o["fill"], fill)
                paid = int(o["qty"]) * fill
                check(o["fee"], paid * 0.0005)
                assert int(o["cash_qty"]) == _lots(cash, fill * 1.0005)
                cash -= paid * 1.0005
            else:
                n = int(o["filled"])
                if kind:
                    cap = ceiling(
                        spec, 0, equity[o["signal_time"][:10]], prev, fill, dist, 0
                    )
                    requested = int(o["requested"])
                    affordable = _lots(cash, fill * 1.0005)
                    expected = min(cap, requested, affordable)
                    assert n == expected, (d, s, o, cash, expected)
                    assert (n > 0) == (o["status"] == "FILLED")
                    if requested == 0:
                        assert o["reason"] == "risk_below_lot"
                    elif n < requested:
                        if affordable < cap:
                            assert o["reason"] == (
                                "cash_limited" if n else "insufficient_cash"
                            )
                        else:
                            assert o["reason"] == "weight_limit"
                if n:
                    check(fill, o["fill_price"])
                check(n * fill * 0.0005, o["commission"])
                cash += n * fill * (-1.0005 if kind else 0.9995)
            assert cash >= -1e-5
        errs.append(abs(cash - float(x["cash"])))
        prev = float(x["equity"])
        check(
            prev, float(x["cash"]) + float(x["market_value"]) + float(x["receivable"])
        )
    assert max(errs) < 1e-5
    return initial, sales, len(orders), max(errs)


def validate_order(
    x, s, entry, price, stop, legs, dist, capital, unit, on_list, ex, prev_nav, spec
):
    assert x["symbol"] == s and x["entry"] == entry and int(x["unit"]) == unit
    assert int(x["initial"]) == legs[0][1]
    assert int(x["layer"]) == len(legs) + 1 <= 4
    check(x["old_stop"], stop)
    check(x["atr"], dist / 2)
    check(x["last"], legs[-1][0])
    q = 0
    if ex:
        why = "ex"
    elif not on_list:
        why = "left_pool"
    elif price == 0:
        why = "no_quote"
    else:
        fill = price * 1.0005
        check(fill, x["fill"])
        if fill < legs[-1][0]:
            why = "price"
        else:
            limit = ceiling(
                spec, len(legs), capital, prev_nav, fill, dist, sum(n for _, n in legs)
            )
            assert int(x["risk_qty"]) == limit
            # Each addition has its own budget. The original request does not cap it.
            q = min(limit, int(x["cash_qty"]))
            why = "filled" if q else "limit" if not limit else "cash"
            if q:
                stop = max(stop, fill - dist)
                loss = fsum(qty * (px - stop) for px, qty in [*legs, (fill, q)])
                check(x["net_risk"], loss / capital)
    assert x["reason"] == why and int(x["qty"]) == q, (x, why, q)
    check(x["stop"], stop)
    return stop


def audit(folder, mode, k, v, pool, rate, step, holdings=None, *, spec):
    dates = v.days
    curve = read(folder / "equity_curve.csv")
    assert dates[120:] == [x["time"][:10] for x in curve]
    extras = read(folder / "adds.csv") if (folder / "adds.csv").exists() else []
    buys, sales, count, cash_err = verify_cash(
        folder, v, curve, extras, risk_rate=rate, spec=spec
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
                    s,
                    date,
                    v.px[s][i, 0],
                    stop,
                    legs,
                    dist,
                    capital,
                    target,
                    s in pool[i],
                    i in events,
                    float(curve[i - 121]["equity"]),
                    spec,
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
                        and s in pool[i]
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
        if spec["anchor"]:
            # A fixed total budget also constrains the sum of all original fills.
            assert (
                fsum(n * px for px, n in legs) / capital <= fsum(spec["caps"]) + 1e-12
            )
            assert (
                fsum(n * dist for _, n in legs) / capital <= fsum(spec["risks"]) + 1e-12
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
            prev_close = float(curve[v.ix[when[j]] - 121]["equity"])
            used = exposure(
                spec, j, capital, prev_close, px, dist, qty, sum(q for _, q in legs[:j])
            )
            value = sizes[j] * price + income[j] - paid[j]
            net = value - prev
            ledger.append(
                dict(
                    **parent,
                    **used,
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
    assert err < 1e-5, err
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
