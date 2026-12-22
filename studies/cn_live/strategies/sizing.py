"""Size the guard02 signals against the confirmed book. Money uses 1/10000 yuan."""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from math import ceil

import numpy as np


UNIT = 10_000
D = Decimal


def lots(symbol, qty):
    n = max(0, int(qty))
    if symbol.startswith("688"):
        return n if n >= 200 else 0
    return n // 100 * 100


def reserve(symbol, price, qty):
    """Limit value + per-child commission/transfer + slippage. Round up to a fen."""
    if not qty:
        return 0
    star = symbol.startswith("688")
    cap = 100_000 if star else 300_000 if symbol.startswith("30") else 1_000_000
    full, tail = divmod(qty, cap)
    parts = [(cap, full), (tail, 1)]
    if star and full and 0 < tail < 200:
        parts = [(cap, full - 1), (cap + tail - 200, 1), (200, 1)]
    fees = 0
    for size, count in parts:
        if size and count:
            gross = price * size
            # Commission 0.05% (min 5 yuan), transfer 0.001%, rounded half up to fen.
            commission = max(500, (gross + 100_000) // 200_000)
            transfer = (gross + 5_000_000) // 10_000_000
            fees += count * (commission + transfer)
    return (fees + (price * qty * 2001 + 199_999) // 200_000) * 100


def affordable(symbol, limit, target, cash):
    lo, hi = 0, min(target, cash // limit)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if reserve(symbol, limit, lots(symbol, mid)) <= cash:
            lo = mid
        else:
            hi = mid - 1
    return lots(symbol, lo)


def entry_cap(history, policy):
    """V ceiling from the 20 true ranges ending on the latest close."""
    if len(history) < 21:
        return None
    bars = history[-21:]
    tr = sum(
        max(high, prev[2]) - min(low, prev[2])
        for prev, (high, low, _) in zip(bars[:-1], bars[1:], strict=True)
    )
    atr_pct = tr / 20 / bars[-1][2]
    factor = max(-1, min(1, (0.025 - atr_pct) / 0.015))
    line = policy["ceiling"] + 0.03 * factor
    return round(min(policy["caps"][0], line - policy["gap"]), 10)


def prepare(close, base, info, rules):
    """Only validated close data, never quotes from a later trading session."""
    policy = rules["policy"]
    feed = close["feed"]
    symbols = {t["symbol"] for t in close["signals"] if t["side"] == "BUY"}
    rows = defaultdict(list)
    for row in feed["rows"]:
        rows[row["symbol"]].append(row)
    if symbols:
        bars = np.load(base / "bars.npy", mmap_mode="r")
        refs = np.load(base / "reference.npy", mmap_mode="r")
        caps = {}
        for symbol in symbols:
            index = info["symbols"].index(symbol)
            hist = []

            # Bring each previous bar into the latest price unit at an ex-date.
            def add(high, low, price, ref, traded, hist=hist):
                if hist and ref and abs(ref - hist[-1][2]) > 0.00001:
                    factor = ref / hist[-1][2]
                    hist[:] = [
                        tuple(round(x * factor, 10) for x in bar) for bar in hist
                    ]
                if traded:
                    hist.append((high, low, price))
                    del hist[:-21]

            for j in np.flatnonzero(bars[index, :, 4] > 0)[-21:]:
                _, high, low, price, _ = bars[index, j]
                add(
                    float(high),
                    float(low),
                    float(price),
                    float(refs[index, j, 0]),
                    True,
                )
            for row in rows[symbol]:
                add(
                    row["high"],
                    row["low"],
                    row["close"],
                    row["preclose"],
                    row["volume"],
                )
            caps[symbol] = entry_cap(hist, policy)
        for t in close["signals"]:
            if t["side"] == "BUY":
                t["cap"] = caps[t["symbol"]]
    return dict(market=close["market"], rows=rows, policy=policy)


def exposure(trades, held, context):
    """Use actual entry prices and highs. Unknown manual stops use the trail bound."""
    entries = {}
    for t in trades:
        if t["status"] != "confirmed":
            continue
        symbol = t["symbol"]
        if t["side"] == "BUY":
            count, _ = entries.get(symbol, (0, t))
            entries[symbol] = (count + t["qty"], t if not count else None)
        else:
            count, first = entries[symbol]
            entries[symbol] = (count - t["qty"], first if count > t["qty"] else None)
    used = 0
    for s, position in held.items():
        mark = context["market"][s]["price"]
        risk = D(mark) * D(str(context["policy"]["trail"]))
        _, entry = entries[s]
        if entry and entry.get("atr"):
            bars = [r for r in context["rows"].get(s, ()) if r["day"] >= entry["day"]]
            # No unadjusted stop is carried across a corporate action.
            if not any(r.get("cash") for r in bars):
                peak = max(
                    [mark, entry["price"], *(round(r["high"] * UNIT) for r in bars)]
                )
                trail = D(peak) * (1 - D(str(context["policy"]["trail"])))
                stop = entry["price"] - 2 * D(entry["atr"]) * UNIT
                risk = max(0, mark - max(stop, trail))
        used += position["qty"] * risk
    return used


def sell_quantity(t, available):
    if not available or t["sell_fraction"] == "0":
        return 0
    if not t["sell_fraction"]:
        return available
    step = 1 if t["symbol"].startswith("688") else 100
    n = ceil(Fraction(t["sell_fraction"]) * available / step) * step
    if step == 1:
        return min(available, max(200, n))
    return available if available - n < 100 else n


def allocate(trades, held, cash, context):
    """In commit order for older days, then by code within each group of signals."""
    pending = [t for t in trades if t["status"] == "pending"]
    if not any(t["source"] != "manual" for t in pending):
        return
    free = cash or 0
    owned = {s: p["qty"] for s, p in held.items()}
    blocked = set(owned)
    if context:
        nav = free + sum(n * context["market"][s]["price"] for s, n in owned.items())
        policy = context["policy"]
        heat = max(0, nav * D(str(policy["budget"])) - exposure(trades, held, context))
    for t in pending:
        if t["source"] != "manual":
            continue
        s, qty = t["symbol"], t["planned_qty"]
        if t["side"] == "BUY":
            blocked.add(s)
            free = max(0, free - reserve(s, t["planned_price"], qty))
            if context:
                heat = max(0, heat - qty * t["planned_price"] * D(str(policy["trail"])))
        else:
            owned[s] = max(0, owned.get(s, 0) - qty)
    for t in sorted(pending, key=lambda t: (t["day"], t["symbol"], t["id"])):
        if t["source"] == "manual":
            continue
        s, price = t["symbol"], t["planned_price"]
        q = frozen = 0
        if t["side"] == "SELL":
            q = sell_quantity(t, owned.get(s, 0))
            owned[s] = owned.get(s, 0) - q
            why = "按已确认持仓计算" if q else "没有可供本笔卖出的已确认持仓"
        elif cash is None:
            why = "现金未校准，请先核对资金"
        elif s in blocked:
            why = "已有持仓或待确认买单，不重复开仓"
        elif not context or not t.get("atr") or not t.get("cap"):
            why = "缺少有效波动数据，暂停建议买入"
        else:
            per_share = D(t["atr"]) * UNIT * 2
            base = min(nav, t["signal_assets"] or nav)
            risk_target = lots(s, base * D(str(policy["risks"][0])) / per_share)
            cap_target = lots(
                s, min(nav * D(t["cap"]), base * D(str(policy["caps"][0]))) / price
            )
            target = min(risk_target, cap_target)
            maximum = min(target, lots(s, heat / per_share))
            q = affordable(s, price, maximum, free)
            frozen = reserve(s, price, q)
            if not free:
                why = "无剩余可用现金"
            elif not target:
                why = "单笔风险或仓位上限不足最低买入量"
            elif maximum < target and q == maximum:
                why = "受剩余组合风险预算限制"
            elif q < maximum:
                why = "受剩余现金及预估费用限制"
            else:
                why = "按单笔风险和仓位上限计算"
            if q:
                blocked.add(s)
                free -= frozen
                heat -= q * per_share
        yield t["id"], q, frozen, why, nav if context and cash is not None else None


def atr_text(value):
    atr = D(str(value or 0))
    if not atr.is_finite() or atr <= 0:
        return None
    n = atr.quantize(D("0.00000001"), rounding=ROUND_HALF_UP)
    return str(n) if n else None
