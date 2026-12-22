"""Trade-level diagnostics for the paired, single-entry A-share books.

Aggregate partial exits into a single position. Cash P&L includes all trading
fees, ex-date entitlements and settlements. Price excursions are gross returns
relative to the entry open, rolled by known ex-date multipliers. Use the entire
entry day and subsequent held bars, but only the open on a full exit day.
Suspensions have no intraday observations. Include any final conversion price.
"""

from collections import defaultdict
from itertools import groupby
from math import fsum

import numpy as np

from studies.cn_cross.validation.refill import bonus, dividend

_FEES = ("commission", "transfer", "stamp", "slippage")


def _cost(x):
    return fsum(x[f] for f in _FEES)


def _rebuild(v, trade, buy, sales, conversion, last):
    """Reconcile each entry against its actual sales, entitlements and marks."""
    s, day, end = trade["symbol"], trade["entry"], trade["exit"]
    start, stop = v.ix[day], v.ix[end or last]
    assert trade["layers"] == 1 and start <= stop
    px = buy["price"]
    q = buy["qty"]
    risk = 2 * buy["atr"] * q
    assert q > 0 and risk > 0 and abs(risk - trade["nominal"] * trade["capital"]) < 1e-5
    assert abs(v.px[s][start, 0] - px) < 1e-8
    cash = -q * px - _cost(buy)
    basis = mark = px
    mfe = mae = 0.0
    sold = 0
    events = v.events.get(s, {})
    for i in range(start, stop + 1):
        d = v.days[i]
        if i > start and i in events:
            e = events[i]
            assert not float(e.get("rights", 0))
            cash += dividend(q, e)
            q += bonus(q, e)
            factor = float(e["multiplier"])
            basis = round(basis * factor, 10)
            mark = round(mark * factor, 10)
            assert basis > 0

        sell = sales.pop((s, d), None)
        op, high, low, close, volume = v.px[s][i]
        if sell is not None:
            assert volume > 0 and abs(sell["price"] - op) < 1e-8
            assert 0 < sell["qty"] <= q and i > start
            cash += sell["qty"] * sell["price"] - _cost(sell)
            q -= sell["qty"]
            sold += 1
        if conversion and d == conversion["settlement"]:
            assert d == end and not volume and conversion["qty"] == q
            high = low = conversion["price"]
            cash += q * high
            q = 0
        elif volume > 0:
            mark = close
            if not q:
                high = low = op
        else:
            continue
        assert q or d == end
        mfe = max(mfe, float(high / basis - 1))
        mae = min(mae, float(low / basis - 1))

    assert (q == 0) == bool(end)
    net = float(cash + q * mark)
    assert abs(net - trade["net"]) < 1e-5, (s, day, net, trade["net"])
    return dict(
        symbol=s,
        entry=day,
        exit=end,
        closed=int(bool(end)),
        qty=buy["qty"],
        price=px,
        risk=risk,
        net=net,
        r=net / risk,
        hold=stop - start,
        mfe=mfe,
        mae=mae,
        sales=sold,
        converted=int(bool(conversion)),
        remaining=q,
    )


def _ratio(num, denominator):
    return num / denominator if denominator else float("nan")


def _mean(values):
    return _ratio(fsum(values), len(values))


def _pf(rows):
    return _ratio(
        fsum(t["net"] for t in rows if t["net"] > 0),
        fsum(-t["net"] for t in rows if t["net"] < 0),
    )


def summarize(b, detail=None):
    """Return a numeric summary. All trade statistics use closed positions.

    Holding time counts exchange-session intervals. Loss streaks use exit
    date then symbol order. Top names are ranked by aggregate net profit.
    Removing them is a ledger sensitivity only, without reallocating cash.
    An undefined statistic, e.g. profit factor without losses, returns NaN.
    """
    if not __debug__:
        raise RuntimeError("Reconciliation needs Python assertions")
    buys, sales = {}, {}
    for x in b.orders:
        if not x["qty"]:
            continue
        assert x["side"] in ("BUY", "SELL")
        tape = buys if x["side"] == "BUY" else sales
        key = x["symbol"], x["day"]
        assert key not in tape
        tape[key] = x
    claims = {(c["symbol"], c["entry"]): c for c in b.conversions}
    assert len(claims) == len(b.conversions)
    rows = []
    for trade in b.done:
        key = trade["symbol"], trade["entry"]
        rows.append(
            _rebuild(
                b.v,
                trade,
                buys.pop(key),
                sales,
                claims.pop(key, None),
                b.daily[-1]["day"],
            )
        )
    assert not (buys or sales or claims)
    assert (
        abs(fsum(t["net"] for t in rows) - (b.daily[-1]["nav"] - b.p["initial"])) < 1e-5
    )
    assert {t["symbol"]: t["remaining"] for t in rows if not t["closed"]} == b.daily[
        -1
    ]["holdings"]
    rows.sort(key=lambda t: (not t["closed"], t["exit"], t["symbol"], t["entry"]))
    closed = [t for t in rows if t["closed"]]
    r = [t["r"] for t in closed]
    wins = [t["net"] for t in closed if t["net"] > 0]
    losses = [-t["net"] for t in closed if t["net"] < 0]
    streaks = groupby(closed, key=lambda t: t["net"] < 0)
    totals = defaultdict(list)
    for t in closed:
        totals[t["symbol"]].append(t["net"])
    symbols = {s: fsum(p) for s, p in totals.items()}
    top = sorted(
        (s for s, p in symbols.items() if p > 0), key=lambda s: (-symbols[s], s)
    )
    positive = fsum(symbols[s] for s in top)
    ranks = {s: i for i, s in enumerate(top, 1)}
    if detail is not None:
        detail.extend(dict(t, name_rank=ranks.get(t["symbol"], 0)) for t in rows)
    others = [t for t in closed if t["symbol"] not in top[:3]]
    net = fsum(t["net"] for t in closed)
    top1 = symbols[top[0]] if top else 0.0
    top3 = fsum(symbols[s] for s in top[:3])
    q = np.quantile(r, [0, 0.05, 0.50, 0.95, 1]) if r else np.full(5, np.nan)
    return dict(
        closed_trades=len(closed),
        open_trades=len(rows) - len(closed),
        closed_net=net,
        open_net=fsum(t["net"] for t in rows if not t["closed"]),
        win_rate=_ratio(len(wins), len(closed)),
        avg_win=_mean(wins),
        avg_loss=_mean(losses),
        payoff=_ratio(_mean(wins), _mean(losses)),
        pf=_pf(closed),
        expectancy=_ratio(net, len(closed)),
        max_loss_streak=max(
            (sum(1 for _ in streak) for loss, streak in streaks if loss), default=0
        ),
        avg_hold=_mean([t["hold"] for t in closed]),
        mean_r=_mean(r),
        median_r=float(q[2]),
        p05_r=float(q[1]),
        p95_r=float(q[3]),
        best_r=float(q[4]),
        worst_r=float(q[0]),
        mean_mfe=_mean([t["mfe"] for t in closed]),
        mean_mae=_mean([t["mae"] for t in closed]),
        top1_share=_ratio(top1, positive),
        top3_share=_ratio(top3, positive),
        net_ex_top1=net - top1,
        net_ex_top3=net - top3,
        pf_ex_top3=_pf(others),
        mean_r_ex_top3=_mean([t["r"] for t in others]),
    )
