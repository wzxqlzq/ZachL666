"""Rebuild each day from fills and the entitlement ledger, separately from the engine."""

from collections import defaultdict
from datetime import date
from math import floor, fsum

from common import close, read


def pct(x, y):
    return 100 * x / y if y else 0.0


def tape(folder, bp, cap, h, m, plan, names):
    records = read(folder / "equity_curve.csv")
    dates = [d.isoformat() for d in h.dates]
    ix = {d: i for i, d in enumerate(dates)}
    assert [r["time"][:10] for r in records] == dates[120:]
    positions = {}
    marks = {}
    bysession = defaultdict(list)
    orders = []
    daily = []
    led = defaultdict(list)
    for e in read(folder / "entitlements.csv"):
        led[e["day"]].append(e)
    sigs = read(folder / "signals.csv")
    raw = read(folder / "orders.csv")
    assert len(sigs) == len(raw)
    pending = {}
    for o, z in zip(raw, sigs, strict=True):
        s = o["symbol"]
        d = o["signal_time"][:10]
        assert (s, o["signal_time"], o["side"]) == (z["symbol"], z["time"], z["side"])
        if o["time"]:
            bysession[o["time"][:10]].append(o)
        if o["side"] == "BUY":
            v = float(z["equity"])
            risk = float(z["risk"])
            atr = float(z["atr"])
            px = float(z["price"])
            budget = v * (bp / 10000)
            close(float(z["stop_distance"]), 2 * atr)
            raw = floor(budget / (2 * atr) / 100) * 100
            limited = raw
            if cap is not None:
                limited = min(raw, floor((v * (cap / 100)) / (100 * px)) * 100)
                assert limited * px <= v * cap / 100 + 1e-6
                if limited < raw:
                    assert (limited + 100) * px > v * cap / 100 - 1e-6
            close(risk, min(budget, v * (cap / 100) * 2 * atr / px) if cap else budget)
            assert m.lots[s] == 100 and int(z["requested"]) == limited
            q = int(o["filled"])
            f = float(o["fill_price"] or 0)
            week = max(w for w in plan if w <= date.fromisoformat(d))
            assert s in plan[week].symbols
            row = dict(
                bp=bp,
                symbol=s,
                name=names.get(s, ""),
                signal=d,
                week=week.isoformat(),
                execution=o["time"][:10],
                state=o["reason"] or "full",
                side=o["side"],
                equity=v,
                atr=atr,
                price=px,
                atr_pct=pct(atr, px),
                target_pct=pct(limited * px, v),
                raw_qty=raw,
                clipped=int(limited < raw),
                unrounded_target_pct=pct(budget * px / (2 * atr), v),
                gap_pct="",
                pre_slip_weight="",
                multiplier="",
                requested0=int(z["requested"]),
                requested=int(o["requested"]),
                filled=q,
                fill=f,
                fill_ratio=pct(q, int(o["requested"])),
                invested=f * q,
                weight_pct=pct(q * f, v),
                signal_risk_pct=pct(2 * atr * int(z["requested"]), v),
            )
            orders.append(row)
            pending[s, d] = row
        else:
            assert o["status"] in ("FILLED", "EXPIRED")
    trades = {
        (t["symbol"], t["entry_time"][:10]): t for t in read(folder / "trades.csv")
    }
    cash = m.initial_cash
    rec = 0.0
    actions = {
        (act.symbol, d.isoformat()): act
        for d, acts in h.actions.items()
        for act in acts
    }
    seen = {}
    finished = []
    for k, u in enumerate(records, 120):
        d = dates[k]
        dd = h.dates[k]
        for ev in led[d]:
            s = ev["symbol"]
            cash += float(ev["cash_change"])
            rec = float(ev["receivable"])
            if ev["kind"] == "ex":
                p = positions[s]
                p["qty"] += int(ev["shares_added"])
                p["div"] += float(ev["dividend"])
                a0 = actions[s, d]
                p["factor"] *= a0.multiplier
                marks[s] = round(marks[s] * a0.multiplier, 10)
        for o in sorted(bysession[d], key=lambda x: (x["side"] != "SELL", x["symbol"])):
            if o["status"] == "CANCELLED":
                assert (
                    o["reason"] == "left_pool"
                    and dd in plan
                    and o["symbol"] not in plan[dd].symbols
                )
                continue
            s = o["symbol"]
            q = int(o["filled"])
            req = int(o["requested"])
            px = float(o["open_price"])
            fee = float(o["commission"])
            assert h.daily[s].data[k, 4] > 0
            close(px, h.daily[s].data[k, 0])
            buy = o["side"] == "BUY"
            f = px * (1.0005 if buy else 0.9995)
            if buy:
                row = pending[s, o["signal_time"][:10]]
                distance = 2 * row["atr"]
                for j in range(ix[row["signal"]] + 1, k + 1):
                    if (s, dates[j]) in actions:
                        distance *= actions[s, dates[j]].multiplier
                factor = distance / (2 * row["atr"])
                ref_close = row["price"] * factor
                raw_shares = floor(row["equity"] * (bp / 1e4) / distance / 100) * 100
                allowed = (
                    min(
                        raw_shares,
                        floor(row["equity"] * (cap / 100) / ref_close / 100) * 100,
                    )
                    if cap
                    else raw_shares
                )
                assert req == allowed, (s, d, req, allowed)
                row.update(
                    multiplier=factor,
                    gap_pct=100 * (px / ref_close - 1),
                    pre_slip_weight=pct(q * px, row["equity"]),
                )
                assert all(
                    h.daily[s].data[l, 4] <= 0 for l in range(ix[row["signal"]] + 1, k)
                )
                row.update(
                    free_before=cash,
                    open=px,
                    distance=distance,
                    actual_risk=pct(distance * q, row["equity"]),
                )
                affordable = floor(cash / (f * 1.0005) / m.lots[s]) * m.lots[s]
                assert q == min(affordable, req)
                if not q:
                    assert o["reason"] == (
                        "risk_below_lot" if req == 0 else "insufficient_cash"
                    )
                    continue
                close(max(0, f - distance), float(o["stop"]))
                assert s not in positions and (o["reason"] == "cash_limited") == (
                    q < req
                )
                t = trades[s, d]
                close(f, float(t["entry_price"]))
                assert q == int(t["entry_shares"])
                positions[s] = dict(
                    order=row,
                    qty=q,
                    div=0.0,
                    factor=1.0,
                    peak=-1e9,
                    peak_day="",
                    t=t,
                    fees=fee,
                )
                cash -= q * f + fee
            else:
                p = positions.pop(s)
                assert q == p["qty"] and d == p["t"]["exit_time"][:10]
                close(f, float(p["t"]["exit_price"]))
                p["fees"] += fee
                cash += q * f - fee
                finished.append(p)
            close(f, float(o["fill_price"]))
            close(fee, q * f * 0.0005)
        mv = {}
        for s, p in positions.items():
            bar = h.daily[s].data[k]
            if bar[4] > 0:
                marks[s] = float(bar[3])
                gain = 100 * (marks[s] / (p["order"]["fill"] * p["factor"]) - 1)
                if gain > p["peak"]:
                    p["peak"] = gain
                    p["peak_day"] = d
            mv[s] = marks[s] * p["qty"]
            if d == "2021-12-31":
                p["initial_mark"] = (
                    mv[s]
                    + p["div"]
                    - p["fees"]
                    - p["order"]["invested"]
                    - float(p["t"]["rights_cost"])
                )
        eq = cash + rec + fsum(mv.values())
        assert len(positions) == int(u["positions"]) and cash >= -0.00001
        for field, y in [
            ("cash", cash),
            ("receivable", rec),
            ("market_value", fsum(mv.values())),
            ("equity", eq),
        ]:
            close(float(u[field]), y)
        weights = sorted((pct(v, eq) for v in mv.values()), reverse=True)
        use = sum(weights)
        hhi = sum((w / use) ** 2 for w in weights) if use else 0.0
        daily.append(
            dict(
                bp=bp,
                day=d,
                equity=eq,
                usage=use,
                n=len(mv),
                cash_pct=pct(cash, eq),
                max_name=max(mv, key=mv.get, default=""),
                top1=sum(weights[:1]),
                top3=sum(weights[:3]),
                hhi=hhi,
                effective=1 / hhi if hhi else 0,
            )
        )
        seen[d] = eq
    for t in orders:
        close(t["equity"], seen[t["signal"]])
    full = []
    for p in finished + list(positions.values()):
        tr = p["t"]
        t = p["order"]
        assert p["qty"] == int(tr["shares"])
        close(float(tr["dividends"]), p["div"])
        close(float(tr["commission"]), p["fees"])
        pnl = (
            p["qty"] * float(tr["last_price"])
            + p["div"]
            - t["invested"]
            - p["fees"]
            - float(tr["rights_cost"])
        )
        close(pnl, float(tr["net_pnl"]))
        full.append(
            dict(
                bp=bp,
                symbol=t["symbol"],
                name=t["name"],
                signal=t["signal"],
                entry=t["execution"],
                exit=tr["exit_time"][:10],
                status=tr["status"],
                reason=tr["exit_reason"],
                atr_pct=t["atr_pct"],
                target_pct=t["target_pct"],
                weight_pct=t["weight_pct"],
                risk_pct=t["actual_risk"],
                requested=t["requested"],
                shares=t["filled"],
                fill_ratio=t["fill_ratio"],
                partial=int(t["state"] == "cash_limited"),
                invested=t["invested"],
                peak_pct=p["peak"],
                peak_day=p["peak_day"],
                net_pct=float(tr["return_pct"]),
                pnl=pnl,
                prior=p.get("initial_mark", 0.0),
            )
        )
    assert len(full) == len(trades)
    close(fsum(t["pnl"] for t in full), daily[-1]["equity"] - m.initial_cash)
    for r in orders:
        for key in ["free_before", "open", "distance", "actual_risk"]:
            r.setdefault(key, "")
    return daily, orders, full
