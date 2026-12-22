"""Independent close-by-close reconstruction. No broker, account, or position classes."""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from math import fsum

from common import args, close, dump, history, read, save, setup
from exposure import Paths


def lot(q):
    return int(q // 100) * 100


def check(a, tag, h, m, plan, paths, names, rows):
    enabled = tag == "refill"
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
        {(x["day"], x["symbol"]): x for x in read(a.run / "attempts.csv")}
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
                elif px * 1.0005 < p["price"]:
                    reason = "below_first"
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
                    available = lot(cash / (price * 1.0005))
                    if side == "BUY":
                        assert s not in alive
                        want = lot(float(z["risk"]) / dist)
                        qty = min(want, available)
                        reason = (
                            "insufficient_cash"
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
                                requested=want,
                                first=qty,
                                price=price,
                                first_cost=qty * price,
                                stop=stop,
                                adjusted_distance=dist,
                                adjstop=stop,
                                partial=int(qty < want),
                                target=want - qty,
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
                                breakouts=0,
                                broke_below_first=0,
                                outside=0,
                                sell_fee=0.0,
                                remaining=float(z["risk"]) - qty * (price - stop),
                            )
                            alive[s] = p
                            new_cost += qty * price * 1.0005
                    else:
                        assert (
                            p["partial"]
                            and not p["add"]
                            and not p["ex"]
                            and p["entry"] < d
                        )
                        risk_lots = lot(p["remaining"] / (price - p["stop"]))
                        want = p["target"]
                        qty = min(want, risk_lots, available)
                        reason = (
                            (
                                "risk_below_lot"
                                if risk_lots < 100
                                else "insufficient_cash"
                            )
                            if not qty
                            else (
                                "full"
                                if qty == want
                                else "cash_limited"
                                if available < risk_lots
                                else "risk_limited"
                                if risk_lots < available
                                else "both_limited"
                            )
                        )
                        if qty:
                            assert qty % 100 == 0 and qty + p["first"] <= p["requested"]
                            assert p["remaining"] - qty * (price - p["stop"]) >= -1e-6
                            close(p["stop"], float(o["stop"]))
                            p.update(
                                add_day=d,
                                add_signal=sig,
                                add=qty,
                                add_price=price,
                                add_cost=qty * price,
                                qty=p["qty"] + qty,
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
        for s in sorted(active | set(alive)):
            if s in pending or h.daily[s].data[k, 4] <= 0:
                continue
            p = alive.get(s)
            side = ""
            c = float(h.daily[s].data[k, 3])
            technical = s in signals[d]
            if not p:
                if technical:
                    side = "BUY"
            elif c <= p["adjstop"] or c < paths.floor[s][k]:
                side = "SELL"
            elif enabled and p["partial"] and not p["add"] and not p["ex"]:
                if s in active:
                    p["eligible_closes"] += 1
                    if technical:
                        p["breakouts"] += 1
                        if c >= p["price"]:
                            side = "ADD"
                            p["tries"] += 1
                        else:
                            p["broke_below_first"] += 1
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
            else:
                tech = paths.technical[s, d]
                close(tech["channel"], float(z["channel"]))
                close(tech["atr"], float(z["atr"]))
                if side == "BUY":
                    dist = 2 * tech["atr"]
                    close(float(z["stop_distance"]), dist)
                    close(eq * 0.01, float(z["risk"]))
                    assert lot(float(z["risk"]) / dist) == int(z["requested"])
                else:
                    assert int(z["requested"]) == p["target"]
                    close(p["remaining"], float(z["risk"]))
            pending[s] = (o, z, dist)
        for p in [*alive.values(), *(v for v in reversed(completed) if v["exit"] == d)]:
            first, add = split_profit(p)
            if p["exit"]:
                realised += first + add
            else:
                rows["marks"].append(
                    dict(
                        account=tag,
                        day=d,
                        symbol=p["symbol"],
                        entry=p["entry"],
                        value=p["qty"] * p["mark"],
                        first=first,
                        add=add,
                    )
                )
        close(
            eq,
            m.initial_cash
            + realised
            + fsum(sum(split_profit(p)) for p in alive.values()),
        )
    assert not ledger and not pair and not pending and not actual
    for p in completed + list(alive.values()):
        s = p["symbol"]
        t = trades.pop((s, p["entry"]))
        assert t["exit_time"][:10] == p["exit"] and t["exit_reason"] == p["exit_reason"]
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
        first, add = split_profit(p)
        close(first + add, float(t["net_pnl"]))
        outcome = (
            "full_entry"
            if not p["partial"]
            else "control"
            if not enabled
            else "added"
            if p["add"]
            else "failed_attempts"
            if p["tries"]
            else "ex_before_signal"
            if p["ex"]
            else "no_signal_open"
            if not p["exit"]
            else "no_signal_closed"
        )
        p.update(
            first_pnl=first,
            add_pnl=add,
            net=first + add,
            net_pct=float(t["return_pct"]),
            outcome=outcome,
            weight=100 * p["first_cost"] / p["equity"],
            combined_weight=100 * (p["first_cost"] + p["add_cost"]) / p["equity"],
        )
        rows["positions"].append(p)
    assert not trades and count == len(raw)
    return dict(
        account=tag,
        days=len(records),
        verified_orders=count,
        positions=len(completed) + len(alive),
        commission=charges,
        max_abs_equity_error=maxerr,
    )


def split_profit(p):
    proceeds = p["mark"] * p["qty"] + p["div"] - p["sell_fee"]
    added = proceeds * p["add"] / (p["first"] + p["add"])
    return proceeds - added - p["first_cost"] * 1.0005, added - p["add_cost"] * 1.0005


def main():
    a = args()
    cfg, m, ts, plan = setup(a)
    h = history(a, cfg, m, plan)
    paths = Paths(h, plan)
    names = {r["symbol"]: r["name"] for r in read(a.run.parent / "004/buys.csv")}
    for r in read(a.data.parent / "pit_sources_20261216/hs300/2026-12-16.csv"):
        if r["code"]:
            ex, c = r["code"].split(".")
            names[c + (".SSE" if ex == "sh" else ".SZSE")] = r["code_name"]
    rows = defaultdict(list)
    tests = []
    for tag in ["base", "refill"]:
        tests.append(check(a, tag, h, m, plan, paths, names, rows))
        print(tests[-1], flush=True)
    for key, v in rows.items():
        save(a.run / (key + ".csv"), v)
    dump(a.run / "verified.json", tests)


if __name__ == "__main__":
    main()
