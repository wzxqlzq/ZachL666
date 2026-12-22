"""Independent close-by-close reconstruction. No broker, account, or position classes."""

import os
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from math import fsum

from common import args, close, dump, history, read, save, setup
from exposure import Paths


def lot(q):
    return int(q // 100) * 100


def check(a, tag, h, m, plan, paths, names, rows):
    bp = 25 if tag == "R025_C050" else 50
    legacy = tag == "F0500L"
    fraction = {
        "R050_C050": 5,
        "R050_C025": 2.5,
        "R050_C075": 7.5,
        "R050_C100": 10,
        "R025_C050": 5,
        "F0500L": 0,
    }[tag] / 100
    step = 0.5
    enabled = True
    eq = m.initial_cash
    folder = a.run / "accounts" / tag
    trades = {
        (r["symbol"], r["entry_time"][:10]): r for r in read(folder / "trades.csv")
    }
    raw = read(folder / "orders.csv")
    sigs = read(folder / "signals.csv")
    records = read(folder / "equity_curve.csv")
    ledger = {(r["symbol"], r["day"]): r for r in read(folder / "entitlements.csv")}
    assert all(x["kind"] == "ex" for x in ledger.values())
    pair = {}
    for r, z in zip(raw, sigs, strict=True):
        key = r["signal_time"][:10], r["symbol"]
        assert (
            key == (z["time"][:10], z["symbol"])
            and z["side"] == r["side"]
            and key not in pair
        )
        pair[key] = (r, z)
    actual = (
        {
            (x["day"], x["symbol"]): x
            for x in read(folder / "attempts.csv")
            if x["account"] == tag
        }
        if enabled
        else {}
    )
    alive = {}
    pending = {}
    cash = m.initial_cash
    realised = 0.0
    charges = 0.0
    count = 0
    completed = []
    maxerr = 0.0
    signals = defaultdict(set)
    for s, d in paths.technical:
        signals[d].add(s)
    for k, record in enumerate(records, 120):
        prior_equity = eq
        dt = h.dates[k]
        d = str(dt)
        assert d == record["time"][:10]
        if dt in plan:
            active = set(plan[dt].symbols)
        for s, p in alive.items():
            ev = paths.acts.get((s, k))
            if not ev:
                continue
            if not p["ex"]:
                p["ex"] = d
            if p["entry"] > str(ev.record):
                continue
            e = ledger.pop((s, d))
            assert not ev.rights and not float(e["receivable"])
            div = float(
                (p["qty"] * Decimal(str(ev.cash))).quantize(
                    Decimal(".01"), rounding=ROUND_HALF_UP
                )
            )
            bonus = int(p["qty"] * (Decimal(str(ev.bonus)) + Decimal(str(ev.transfer))))
            assert bonus == int(e["shares_added"])
            close(div, float(e["cash_change"]))
            close(div, float(e["dividend"]))
            cash += div
            p["div"] += div
            p["qty"] += bonus
            p["factor"] *= ev.multiplier
            p["adjstop"] = round(p["adjstop"] * ev.multiplier, 10)
            p["mark"] = round(p["mark"] * ev.multiplier, 10)
            if bonus and ev.listing:
                p["lock"] = max(p["lock"], str(ev.listing))
        rank = 0
        before_new = None
        new_cost = 0.0
        for s in sorted(
            list(pending),
            key=lambda s: ({"SELL": 0, "BUY": 1, "ADD": 2}[pending[s][0]["side"]], s),
        ):
            o, z, dist = pending[s]
            side = o["side"]
            sig = z["time"][:10]
            want = int(z["requested"])
            p = alive.get(s)
            px, _, _, _, vol = map(float, h.daily[s].data[k])
            reason = ""
            if side == "BUY" and s not in active:
                reason = "left_pool"
            elif side == "ADD":
                assert paths.idx[sig] + 1 == k
                if p["ex"]:
                    reason = "ex"
                elif s not in active:
                    reason = "left_pool"
                elif vol <= 0:
                    reason = "suspended"
                elif px * 1.0005 < p["legs"][-1]["price"]:
                    reason = "below_last"
            else:
                if side == "BUY" and (s, k) in paths.acts:
                    dist *= paths.acts[s, k].multiplier
                    pending[s] = (o, z, dist)
                if vol <= 0 or (side == "SELL" and p["lock"] > d):
                    continue
            del pending[s]
            assert o["time"][:10] == d, (s, d, o)
            rank += 1
            prev = cash
            if side != "SELL" and before_new is None:
                before_new = cash
            qty = 0
            fee = 0.0
            price = 0.0
            state = "CANCELLED"
            if not reason:
                close(px, float(o["open_price"]))
                price = px * (0.9995 if side == "SELL" else 1.0005)
                if side == "SELL":
                    assert p["entry"] < d and p["add_day"] < d
                    want = qty = p["qty"]
                    p["exit"] = d
                    p["exit_reason"] = z["reason"]
                    p["mark"] = price
                    p["sell_fee"] = price * qty * 0.0005
                    cash += price * qty - p["sell_fee"]
                    del alive[s]
                    completed.append(p)
                else:
                    first = side == "BUY"
                    if first:
                        assert s not in alive
                    else:
                        assert p and s in active and not p["ex"] and p["entry"] < d
                    n = (dist if first else p["adjusted_distance"]) / 2
                    orig = lot(float(z["risk"]) / (2 * n)) if first else p["requested"]
                    level = 1 if first else len(p["legs"]) + 1
                    original_first = 0 if first else p["first"]
                    old_qty = 0 if first else p["qty"]
                    available = lot(prev / (price * 1.0005))
                    # Independently size from the previous reconstructed book as fractions of capital.
                    atr_frac = n / price
                    risk_weight = bp / (20000 * atr_frac)
                    risk_lots = lot(prior_equity * risk_weight / price)
                    money_lots = (
                        lot(prior_equity * fraction / price) if not legacy else None
                    )
                    limit = "original"
                    if legacy:
                        want = orig
                    else:
                        limit = (
                            "risk"
                            if risk_weight < fraction
                            else "capital"
                            if risk_weight > fraction
                            else "equal"
                        )
                        want = min(risk_lots, money_lots)
                        if first and want > orig:
                            want = orig
                        assert (limit != "risk" or risk_lots <= money_lots) and (
                            limit != "capital" or money_lots <= risk_lots
                        )
                    qty = min(want, available)
                    source = (
                        "cash"
                        if qty < want
                        else "original"
                        if legacy
                        else "signal"
                        if first and orig < min(risk_lots, money_lots)
                        else limit
                    )
                    if not legacy:
                        assert qty * 2 * n <= prior_equity * bp / 1e4 + 1e-5
                        assert qty * price <= prior_equity * fraction + 1e-5
                        assert qty + 100 > min(
                            risk_lots,
                            money_lots,
                            available,
                            orig if first else available,
                        )
                        if first:
                            assert qty <= orig
                    assert qty % 100 == 0 and qty * price * 1.0005 <= cash + 1e-5
                    rows["sizing"].append(
                        dict(
                            scheme=tag,
                            date=d,
                            symbol=s,
                            layer=level,
                            shares=qty,
                            side=side,
                            signal=sig,
                            first_date=d if first else p["entry"],
                            equity_day=str(h.dates[k - 1]),
                            E=prior_equity,
                            N=n,
                            P=price,
                            atr_pct=100 * atr_frac,
                            original_signal_shares=orig,
                            first_filled=qty if first else original_first,
                            risk_shares=risk_lots,
                            capital_shares=money_lots,
                            cash_shares=available,
                            target=want,
                            plan_limit=limit,
                            lot_tie=int(not legacy and risk_lots == money_lots),
                            actual_limit=source,
                            cash_before=prev,
                            cash_after=prev - price * qty * 1.0005,
                            commission=price * qty * 0.0005,
                            amount=price * qty,
                            value_pct=price * qty * 100 / prior_equity,
                            risk_pct=2 * n * qty * 100 / prior_equity,
                            position_pct=(old_qty + qty) * price * 100 / prior_equity,
                            stop=o["stop"],
                            rank=rank,
                            reason=o["reason"],
                        )
                    )
                    if first:
                        reason = (
                            "risk_below_lot"
                            if not want
                            else "insufficient_cash"
                            if not qty
                            else "cash_limited"
                            if qty < want
                            else ""
                        )
                        if qty:
                            stop = max(0.0, price - dist)
                            close(stop, float(o["stop"]))
                            p = dict(
                                account=tag,
                                symbol=s,
                                name=names.get(s, s),
                                signal=sig,
                                entry=d,
                                exit="",
                                exit_reason="",
                                equity=float(z["equity"]),
                                budget=float(z["risk"]),
                                requested=orig,
                                first=qty,
                                price=price,
                                first_cost=qty * price,
                                stop=stop,
                                adjusted_distance=dist,
                                adjstop=stop,
                                partial=int(qty < want),
                                legs=[
                                    dict(
                                        day=d,
                                        qty=qty,
                                        price=price,
                                        stop=stop,
                                        net=qty * (price - stop),
                                    )
                                ],
                                high_weight=0.0,
                                qty=qty,
                                mark=price,
                                div=0.0,
                                factor=1.0,
                                ex="",
                                lock="",
                                peak=-1e9,
                                peak_day="",
                                add_day="",
                                add_signal="",
                                add=0,
                                add_price=0.0,
                                add_cost=0.0,
                                tries=0,
                                cash_rejects=0,
                                first_failure="",
                                last_failure="",
                                eligible_closes=0,
                                outside=0,
                                sell_fee=0.0,
                            )
                            alive[s] = p
                            new_cost += qty * price * 1.0005
                    else:
                        assert (
                            not p["ex"]
                            and p["legs"][-1]["day"] < d
                            and len(p["legs"]) < 4
                        )
                        S = max(p["adjstop"], price - p["adjusted_distance"])
                        old_risk = fsum(
                            (leg["price"] - S) * leg["qty"] for leg in p["legs"]
                        )
                        reason = (
                            "risk_below_lot"
                            if not want
                            else "insufficient_cash"
                            if not qty
                            else "full"
                            if qty == want
                            else "cash_limited"
                        )
                        if qty:
                            close(S, float(o["stop"]))
                            net = (
                                p["first_cost"]
                                + p["add_cost"]
                                + price * qty
                                - S * (p["qty"] + qty)
                            )
                            close(net, old_risk + qty * (price - S))
                            p["legs"].append(
                                dict(day=d, qty=qty, price=price, stop=S, net=net)
                            )
                            p.update(
                                add_day=d,
                                add_signal=sig,
                                add=p["add"] + qty,
                                add_price=price,
                                add_cost=p["add_cost"] + price * qty,
                                qty=p["qty"] + qty,
                                adjstop=S,
                            )
                    cash -= price * qty * 1.0005
                state = "FILLED" if qty else "REJECTED"
                assert int(o["requested"]) == want, (d, s, want, o)
                if qty:
                    fee = qty * price * 0.0005
                    close(float(o["fill_price"]), price)
            close(fee, float(o["commission"]))
            charges += fee
            assert cash >= -1e-5
            assert (o["status"], o["reason"], int(o["filled"])) == (
                state,
                reason,
                qty,
            ), (d, s, state, reason, qty, o)
            if side == "ADD":
                t = actual.pop((d, s))
                assert (t["signal"], t["reason"], int(t["filled"]), t["entry"]) == (
                    sig,
                    reason,
                    qty,
                    p["entry"],
                )
                assert int(t["layer"]) == len(p["legs"]) + (not qty)
                close(float(t["N"]), p["adjusted_distance"] / 2)
                close(float(t["stop"]), p["adjstop"])
                if qty:
                    assert (
                        qty % 100 == 0
                        and qty <= want
                        and (not legacy or qty <= p["requested"])
                    )
                    close(float(t["net"]), p["legs"][-1]["net"])
                close(float(t["cash_before"]), prev)
                close(float(t["cash_after"]), cash)
                if not qty:
                    p["cash_rejects"] += int(reason == "insufficient_cash")
                    p["last_failure"] = reason
                    if not p["first_failure"]:
                        p["first_failure"] = reason
            rows["execution"].append(
                dict(
                    account=tag,
                    day=d,
                    rank=rank,
                    symbol=s,
                    side=side,
                    signal=sig,
                    status=state,
                    reason=reason,
                    requested=int(o["requested"]),
                    filled=qty,
                    price=price,
                    commission=fee,
                    before=prev,
                    after=cash,
                    after_sells=before_new,
                    new_cost=new_cost,
                )
            )
            count += 1
        for s, p in alive.items():
            bar = h.daily[s].data[k]
            if bar[4] > 0:
                p["mark"] = float(bar[3])
                peak = 100 * (p["mark"] / (p["price"] * p["factor"]) - 1)
                if peak > p["peak"]:
                    p["peak"] = peak
                    p["peak_day"] = d
        value = fsum(p["mark"] * p["qty"] for p in alive.values())
        eq = cash + value
        for key, v in [
            ("cash", cash),
            ("receivable", 0.0),
            ("market_value", value),
            ("equity", eq),
            ("positions", len(alive)),
        ]:
            close(float(record[key]), v)
        maxerr = max(maxerr, abs(eq - float(record["equity"])))
        weights = []
        stress = 0.0
        cost_risk = 0.0
        for p in alive.values():
            w = 100 * p["mark"] * p["qty"] / eq
            p["high_weight"] = max(p["high_weight"], w)
            weights.append(w)
            stress += max(p["mark"] - p["adjstop"], 0) * p["qty"]
            cost_risk += max(
                0.0,
                p["first_cost"] + p["add_cost"] - p["qty"] * p["adjstop"] - p["div"],
            )
        weights.sort(reverse=True)
        values = sorted([x["qty"] * x["mark"] for x in alive.values()], reverse=True)
        denom = fsum(values)
        eff = denom**2 / fsum(x * x for x in values) if values else 0.0
        in_stock = [x / denom for x in values]
        assert not weights or 1 - 1e-8 <= eff <= len(weights) + 1e-8
        assert eq > 0
        if weights:
            close(1 / eff, fsum(x * x for x in in_stock))
            close(fsum(weights[:3]), fsum(in_stock[:3]) * value * 100 / eq)
        close(eq, denom - max(-cash, 0) + max(cash, 0))

        rows["daily"].append(
            dict(
                account=tag,
                day=d,
                equity=eq,
                cash=cash,
                stock_value=value,
                debt=max(0, -cash),
                debt_pct=100 * max(0, -cash) / eq,
                usage=sum(weights),
                effective=eff,
                stock_top1=100 * sum(in_stock[:1]),
                stock_top3=100 * sum(in_stock[:3]),
                largest=max(
                    alive, key=lambda u: alive[u]["mark"] * alive[u]["qty"], default=""
                ),
                names=len(weights),
                top1=sum(weights[:1]),
                top3=sum(weights[:3]),
                hhi=sum(w * w for w in weights) / sum(weights) ** 2 if weights else 0,
                stop_gap_pct=100 * stress / eq,
                principal_risk_pct=100 * cost_risk / eq,
            )
        )
        for s in sorted(active | set(alive)):
            if s in pending or h.daily[s].data[k, 4] <= 0:
                continue
            p = alive.get(s)
            side = ""
            c = float(h.daily[s].data[k, 3])
            technical = s in signals[d]
            if not p:
                if technical and eq > 0:
                    side = "BUY"
            elif c <= p["adjstop"] or c < paths.floor[s][k]:
                side = "SELL"
            elif enabled and not p["ex"] and len(p["legs"]) < 4:
                if s in active:
                    p["eligible_closes"] += 1
                    trigger = p["legs"][-1]["price"] + step * p["adjusted_distance"] / 2
                    if c >= trigger:
                        side = "ADD"
                        p["tries"] += 1
                else:
                    p["outside"] += 1
            if not side:
                continue
            o, z = pair.pop((d, s))
            assert side == o["side"]
            close(c, float(z["price"]))
            close(eq, float(z["equity"]))
            dist = 0.0
            if side == "SELL":
                assert z["reason"] == (
                    "fixed_stop" if c <= p["adjstop"] else "breakdown"
                )
                assert int(z["requested"]) == p["qty"]
            elif side == "BUY":
                tech = paths.technical[s, d]
                close(tech["channel"], float(z["channel"]))
                close(tech["atr"], float(z["atr"]))
                dist = tech["atr"] * 2
                close(float(z["stop_distance"]), dist)
                close(eq * bp / 1e4, float(z["risk"]))
                assert lot(float(z["risk"]) / dist) == int(z["requested"])
            else:
                assert int(z["requested"]) == (p["requested"] if legacy else 0)
                close(trigger, float(z["channel"]))
                close(p["adjusted_distance"] / 2, float(z["atr"]))
                close(0 if legacy else eq * bp / 10000, float(z["risk"]))
            pending[s] = (o, z, dist)
        for p in reversed(completed):
            if p["exit"] != d:
                break
            realised += sum(split_profit(p))
        if d == "2021-12-31":
            for p in alive.values():
                for leg, prior in zip(p["legs"], split_profit(p), strict=True):
                    leg["prior"] = prior
        close(
            eq,
            m.initial_cash
            + realised
            + fsum(sum(split_profit(p)) for p in alive.values()),
        )
    for s, (o, z, dist) in pending.items():
        assert o["status"] == "EXPIRED" and not o["time"]
        count += 1
    assert not ledger and not pair and not actual
    for p in completed + list(alive.values()):
        s = p["symbol"]
        t = trades.pop((s, p["entry"]))
        assert t["exit_time"][:10] == p["exit"] and t["exit_reason"] == p["exit_reason"]
        if not p["add"]:
            price_path = paths.outcome(
                dict(symbol=s, execution=p["entry"], distance=p["adjusted_distance"])
            )
            assert (price_path[0], price_path[2]) == (p["exit"], p["exit_reason"])
            close(price_path[1], p["peak"])
        assert (
            int(t["shares"]) == p["qty"]
            and int(t["entry_shares"]) == p["first"] + p["add"]
        )
        close(
            float(t["entry_price"]),
            (p["first_cost"] + p["add_cost"]) / (p["first"] + p["add"]),
        )
        close(
            float(t["commission"]),
            0.0005 * (p["first_cost"] + p["add_cost"]) + p["sell_fee"],
        )
        close(float(t["dividends"]), p["div"])
        close(float(t["stop"]), p["adjstop"])
        amounts = split_profit(p)
        close(sum(amounts), float(t["net_pnl"]))
        for level, (leg, amt) in enumerate(zip(p["legs"], amounts, strict=True), 1):
            prev = leg.get("prior", 0.0)
            rows["legs"].append(
                dict(
                    account=tag,
                    symbol=s,
                    name=p["name"],
                    entry=p["entry"],
                    exit=p["exit"],
                    level=level,
                    day=leg["day"],
                    qty=leg["qty"],
                    price=leg["price"],
                    stop=leg["stop"],
                    net_risk=leg["net"],
                    risk_pct=100 * leg["net"] / p["equity"],
                    amount=leg["price"] * leg["qty"],
                    requested=p["requested"],
                    pnl=amt,
                    prior=prev,
                    post2021=amt - prev
                    if not p["exit"] or p["exit"] >= "2022"
                    else 0.0,
                )
            )
        p.update(
            layer_count=len(p.pop("legs")),
            first_pnl=amounts[0],
            add_pnl=sum(amounts[1:]),
            net=sum(amounts),
            net_pct=float(t["return_pct"]),
            weight=100 * p["first_cost"] / p["equity"],
            combined_weight=100 * (p["first_cost"] + p["add_cost"]) / p["equity"],
        )
        rows["positions"].append(p)
    assert not trades and count == len(raw)
    return dict(
        account=tag,
        days=len(records),
        verified_orders=count,
        eligible_buys=len(rows["sizing"]),
        buy_fills=sum(x["shares"] > 0 for x in rows["sizing"]),
        positions=len(completed) + len(alive),
        commission=charges,
        max_abs_equity_error=maxerr,
    )


def split_profit(p):
    proceeds = p["mark"] * p["qty"] + p["div"] - p["sell_fee"]
    qty = sum(x["qty"] for x in p["legs"])
    allocated = [proceeds * x["qty"] / qty for x in p["legs"]]
    allocated[0] = proceeds - fsum(allocated[1:])
    return [
        v - x["qty"] * x["price"] * 1.0005
        for v, x in zip(allocated, p["legs"], strict=True)
    ]


def main():
    a = args()
    cfg, m, ts, plan = setup(a)
    h = history(a, cfg, m, plan)
    paths = Paths(h, plan)
    names = {}
    ix = int(os.environ["SIZE_BATCH"])
    assert (a.run / f"replay{ix}.json").exists()
    groups = [
        ["F0500L", "R050_C050", "R050_C025"],
        ["R050_C075", "R050_C100", "R025_C050"],
    ]
    tests = []
    for tag in groups[ix]:
        rows = defaultdict(list)
        tests.append(check(a, tag, h, m, plan, paths, names, rows))
        folder = a.run / "accounts" / tag
        for key in ["legs", "daily", "positions", "sizing"]:
            save(folder / (key + ".csv"), rows[key])
        print(tests[-1], flush=True)
    dump(a.run / f"verified{ix}.json", tests)


if __name__ == "__main__":
    main()
