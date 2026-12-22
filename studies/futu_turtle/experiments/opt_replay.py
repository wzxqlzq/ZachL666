"""Variant research replay. Parity with 005 is checked before any ranking."""

from types import SimpleNamespace as NS
from math import floor
from .fees import fees
from .margin import accrue
from .engine import stats
from .market import rows

START = 60000.0


def simulate(days, syms, rule, *, slip=5, rate=0.048, year=0, folder=None):
    window = rule.get("window", 20)
    exit_n = rule.get("exit_window", 10)
    entry = rule.get("entry", "high")
    selector = rule.get("select", "all")
    cap = rule.get("cap", 2.0)
    own = rule.get("stock_cap", 10.0)
    risk = rule.get("risk", 0.01)
    max_layers = rule.get("layers", 4)
    market = rule.get("market", 10)
    add_ratio = rule.get("add_ratio", 1.0)
    step = rule.get("step", 1.0)
    a = NS(cash=START, interest=0.0, income=[], cfg=NS(interest=rate))
    n = len(syms)
    idx = range(n)
    qty = [0] * n
    layers = [0] * n
    state = [None] * n
    last_exit = [-100] * n
    pctr = 0
    prev = None
    fee = slippage = dividends = 0.0
    blocks = 0
    series = []
    hour = []
    hour_rows = []
    daily = []
    exp = []
    trades = []
    orders = []
    carry = []
    total_layers = peak_layers = 0
    peak_buy = 0
    for k, (d, f, allowed, div, bars) in enumerate(days):
        if year and d.year != year:
            continue
        if prev:
            accrue(a, prev, d)
        before_d = a.interest
        for i, v in enumerate(div):
            if v and qty[i]:
                amount = v * qty[i]
                dividends += amount
                a.cash += amount
                state[i].div += amount
                carry.append(
                    dict(date=d, symbol=syms[i], amount=amount, reason="dividend")
                )
        eligible = allowed[selector]
        for j, now, end, source, op, cl, signal in bars:
            for i, bar in signal:
                feat = f[i]
                atr = feat.atr
                pos = state[i]
                h = bar.h
                lo = bar.l
                channel = feat.lo[exit_n]
                sell = False
                if pos is not None:
                    pos.peak = max(pos.peak, h)
                    if rule.get("trail"):
                        pos.stop = max(pos.stop, pos.peak - rule["trail"] * atr)
                    if lo < pos.stop:
                        sell = True
                        reason = "stop"
                    elif (bar.c if rule.get("close_exit") else lo) < channel:
                        sell = True
                        reason = "channel"
                    elif k - pos.start < rule.get("failed", 0) and bar.c < pos.line:
                        sell = True
                        reason = "failed"
                    elif (
                        h > pos.next
                        and h > feat.ema
                        and (not rule.get("add_close") or bar.c > pos.next)
                        and (not rule.get("once") or k != pos.last_buy)
                    ):
                        line = pos.next
                        reason = "add"
                    else:
                        continue
                else:
                    if (
                        "max_names" in rule
                        and sum(x > 0 for x in qty) >= rule["max_names"]
                    ):
                        continue
                    if i not in eligible or (entry == "skip" and j == 1):
                        continue
                    if rule.get("cool") and k - last_exit[i] <= rule["cool"]:
                        continue
                    line = feat.hi[window]
                    if not (h > line and lo > line - 2 * atr and h > feat.ema):
                        continue
                    if entry == "close" and bar.c <= line:
                        continue
                    if entry == "cushion" and h <= line + 0.25 * atr:
                        continue
                    reason = "enter"
                if not sell and (layers[i] >= max_layers or total_layers >= market):
                    continue
                equity = a.cash + sum(qty[u] * op[u] for u in idx)
                size = (
                    qty[i]
                    if sell
                    else floor(equity * risk * (add_ratio if pos else 1.0) / (2 * atr))
                )
                if not size:
                    continue
                sign = -1 if sell else 1
                price = op[i] * (1 + sign * slip / 10000)
                cost = sum(
                    fees(d, size, price * size, "SELL" if sell else "BUY").values()
                )
                friction = abs(price - op[i]) * size
                equity_after = equity - cost - friction
                if not sell and (
                    equity - a.cash + size * op[i] > cap * equity_after
                    or (qty[i] + size) * op[i] > own * equity_after
                ):
                    blocks += 1
                    continue
                change = -sign * size * price - cost
                a.cash += change
                fee += cost
                slippage += friction
                qty[i] += sign * size
                prior_layers = layers[i]
                if sell:
                    total_layers -= layers[i]
                    trades.append(
                        dict(
                            symbol=syms[i],
                            opened=pos.opened,
                            exit_time=now,
                            reason=reason,
                            layers=layers[i],
                            pnl=change - pos.spent + pos.div,
                            days=(d - pos.opened.date()).days,
                            status="closed",
                        )
                    )
                    last_exit[i] = k
                    layers[i] = 0
                    state[i] = None
                else:
                    if not pos:
                        pos = state[i] = NS(
                            start=k,
                            opened=now,
                            line=line,
                            spent=0.0,
                            div=0.0,
                            peak=op[i],
                        )
                    pos.spent -= change
                    pos.last_buy = k
                    pos.next = line + step * atr
                    pos.stop = line - 2 * atr
                    total_layers += 1
                    layers[i] += 1
                    peak_layers = max(peak_layers, total_layers)
                    after = 1 - a.cash / equity_after
                    peak_buy = max(peak_buy, after)
                    assert (
                        after <= cap + 1e-8
                        and total_layers <= market
                        and layers[i] <= max_layers
                    )
                assert qty[i] >= 0 and source < now
                orders.append(
                    dict(
                        time=now,
                        source=source,
                        symbol=syms[i],
                        reason=reason,
                        side="SELL" if sell else "BUY",
                        qty=size,
                        raw=op[i],
                        fill=price,
                        fees=cost,
                        slippage=friction,
                        cash=a.cash,
                        before=equity,
                        layer_before=prior_layers,
                        layers=total_layers,
                        atr=atr,
                        entry=feat.hi[window],
                        channel=channel,
                        high=h,
                        low=lo,
                        close=bar.c,
                    )
                )
            val = a.cash + sum(qty[u] * cl[u] for u in idx)
            assert val > 0
            hour.append(val)
            exp.append(1 - a.cash / val)
            if folder:
                hour_rows.append(
                    dict(
                        time=end,
                        equity=val,
                        cash=a.cash,
                        layers=total_layers,
                        **{s[3:]: qty[i] for i, s in enumerate(syms)},
                    )
                )
        series.append(val)
        daily.append(
            dict(date=d, equity=val, cash=a.cash, interest=before_d, exposure=exp[-1])
        )
        if d.year == 2025:
            pctr = len(series)
        prev = d
    done = len(trades)
    for i, p in enumerate(state):
        if p:
            trades.append(
                dict(
                    symbol=syms[i],
                    opened=p.opened,
                    exit_time=end,
                    reason="mark",
                    layers=layers[i],
                    pnl=cl[i] * qty[i] - p.spent + p.div,
                    days=(prev - p.opened.date()).days,
                    status="open",
                )
            )
    assert abs(sum(t["pnl"] for t in trades) - a.interest + START - val) < 0.00001
    closed = trades[:done]
    s = stats(series, hour, START)
    s.update(
        fills=len(orders),
        closed=done,
        unclosed=len(trades) - done,
        wins=sum(t["pnl"] > 0 for t in closed),
        profit_factor=sum(max(0, t["pnl"]) for t in closed)
        / max(1e-8, -sum(min(0, t["pnl"]) for t in closed)),
        avg_exposure=sum(exp) / len(exp),
        max_layers=peak_layers,
        peak_buy=peak_buy,
        blocks=blocks,
        fees=fee,
        slippage=slippage,
        interest=a.interest,
        dividends=dividends,
        no_best=s["total"] - max([0] + [t["pnl"] for t in trades]) / START,
        y25=series[pctr - 1] / START - 1 if pctr else None,
        y26=series[-1] / (series[pctr - 1] if pctr else START) - 1
        if pctr < len(series)
        else None,
    )
    if folder:
        folder.mkdir()
        for name, items in [
            ("orders", orders),
            ("trades", trades),
            ("daily", daily),
            ("income", sorted(a.income + carry, key=lambda v: v["date"])),
        ]:
            rows(folder / (name + ".csv"), items)
    return NS(metrics=s, orders=orders, daily=daily, hour=hour_rows, trades=trades)
