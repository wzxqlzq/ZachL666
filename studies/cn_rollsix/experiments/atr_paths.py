"""Lower-band events, independent of portfolio availability. Prices in fen."""

import os
import math
from collections import deque
from itertools import product
from datetime import time
import numpy as np
from studies.manage import digest
from .phase_replay import DATA_HASH, seeds, root_hash, PERIODS
from .report import write
from .run import get_args, prepare
from .data import load
from ..validation.audit import check
from ..strategies.rollsix import WilderATR

WINDOWS = ("all", "pre", "post")
PATHS = ("near", "high", "low")
STOPS = (0.5, 1, 1.5)


def ceil(x):
    return math.ceil(x - 1e-8)


def fen(x):
    return int(round(x * 100))


def levels(bars, prior):
    w = WilderATR(84)
    history = deque(maxlen=21)
    for b, _ in prior:
        w.push(b)
        history.append(fen(b.close_price))
    levels_by_day = {}
    for b in bars:
        a = w.push(b) * 100
        c = fen(b.close_price)
        history.append(c)
        if b.datetime.time() != time(10):
            continue
        day = b.datetime.date().isoformat()
        mid = (fen(b.high_price) + fen(b.low_price)) / 2
        total = sum(
            abs(q - p) for q, p in zip(history, list(history)[1:], strict=False)
        )
        er = abs(c - history[0]) / total if total else 0
        bid = math.floor(mid - 2 * a + 1e-8)
        levels_by_day[day] = dict(
            day=day,
            close10=c,
            mid=mid,
            atr=a,
            er=er,
            flat=er <= 0.30,
            eligible=c > bid,
            bid=bid,
            center=ceil(mid),
            upper=ceil(mid + 2 * a),
            stop_fen=ceil(a / 2),
        )
    return levels_by_day


def vertices(b, mode):
    o, h, low, c = map(fen, (b.open_price, b.high_price, b.low_price, b.close_price))
    if mode == "high" or (mode == "near" and h - o < o - low):
        return o, h, low, c
    return o, low, h, c


def trace(seq, bid, pen, target):
    """seq: (day offset, 5m end, ohlc vertices, cumulative dividends in fen).
    Interpolate only the entry vertex on a continuous leg. On gaps use the open.
    """
    entry = hit = touch = None
    mae = 0
    for lag, stamp, marks, div in seq:
        for j, px in enumerate(marks):
            if entry is None:
                if lag or stamp > 1430:
                    return None
                if px > bid - pen:
                    continue
                entry = px if j == 0 else bid
                initial = 0 if j == 0 else pen
                entered = stamp
            x = px + div
            mae = max(mae, entry - x)
            if touch is None and x >= target - 1e-8:
                touch = lag
            if x >= target + pen - 1e-8:
                hit = lag
                break
        if hit is not None:
            break
    if entry is None:
        return None
    return dict(
        entry=entry,
        stamp=entered,
        initial=initial,
        hit=hit is not None,
        touched=touch is not None,
        wait=hit,
        mae=round(mae, 6),
    )


def event_data(days, levels, bars, sub):
    dates = list(days)
    children = {
        d: [c for b in bars[8 * i : 8 * i + 8] for c in sub[b.datetime] if c.volume]
        for i, d in enumerate(dates)
    }
    rows = []
    for i, d in enumerate(dates):
        t = levels[d]
        if not t["eligible"] or t["bid"] < fen(days[d].lower):
            continue
        start = [b for b in children[d] if time(10) < b.datetime.time() <= time(14, 30)]
        if not any(fen(b.low_price) <= t["bid"] for b in start):
            continue
        for path in PATHS:
            sequence = []
            div = 0
            for lag, day in enumerate(dates[i : i + 5]):
                if lag:
                    div += days[day].dividend * 100
                for b in children[day]:
                    tm = b.datetime.hour * 100 + b.datetime.minute
                    if lag or tm > 1000:
                        sequence.append((lag, tm, vertices(b, path), div))
                if lag not in (0, 1, 4):
                    continue
                for pen, target in product((0, 1), ("center", "upper")):
                    result = trace(sequence, t["bid"], pen, t[target])
                    if result:
                        rows.append(
                            dict(
                                **t,
                                mode="through" if pen else "touch",
                                path=path,
                                target=target,
                                sessions=lag + 1,
                                last=day,
                                **result,
                                mae_atr=result["mae"] / t["atr"],
                            )
                        )
    return rows


def quantile(a, p):
    return float(np.quantile(a, p)) if a else None


def panels(levels, events):
    summary = []
    distribution = []
    for window, screen in product(WINDOWS, ("flat", "all")):
        _, start, end = PERIODS[window]
        base = [
            t
            for d, t in levels.items()
            if start <= d <= end and (screen == "all" or t["flat"])
        ]
        dist = [t["atr"] for t in base]
        distribution.append(
            dict(
                window=window,
                screen=screen,
                days=len(base),
                eligible=sum(t["eligible"] for t in base),
                atr25=quantile(dist, 0.25),
                atr50=quantile(dist, 0.5),
                atr75=quantile(dist, 0.75),
                one_fen=sum(t["stop_fen"] == 1 for t in base),
            )
        )
        groups = {}
        for r in events:
            if (
                start <= r["day"]
                and r["last"] <= end
                and (screen == "all" or r["flat"])
            ):
                k = (r["mode"], r["path"], r["target"], r["sessions"])
                groups.setdefault(k, []).append(r)
        for (mode, path, target, sessions), g in sorted(groups.items()):
            reached = [r for r in g if r["hit"]]
            dist = [r["mae_atr"] for r in reached]
            meta = dict(
                window=window,
                screen=screen,
                mode=mode,
                path=path,
                target=target,
                sessions=sessions,
                n=len(g),
                touch=sum(r["touched"] for r in g),
                hit=len(reached),
                hit_rate=len(reached) / len(g),
                mae50=quantile(dist, 0.5),
                mae75=quantile(dist, 0.75),
                mae90=quantile(dist, 0.9),
            )
            for mult in STOPS:

                def stopped(r, mult=mult):
                    return r["mae"] + 1e-8 >= ceil(mult * r["atr"])

                early = sum(stopped(r) for r in reached)
                stop = sum(stopped(r) for r in g)
                wins = len(reached) - early
                summary.append(
                    dict(
                        **meta,
                        mult=mult,
                        instant=sum(r["initial"] >= ceil(mult * r["atr"]) for r in g),
                        stopped=stop,
                        lost_rebounds=early,
                        missed_rate=early / len(reached) if reached else None,
                        target_first=wins,
                        win_fraction=wins / len(g),
                        neither=len(g) - stop - wins,
                    )
                )
    return distribution, summary


def main(a):
    rules, h = prepare(a)
    check(
        (a.market, a.symbol, a.capital, a.zero_slip_commission, a.atr_n, a.daily_atr)
        == ("CN", "601288.SSE", 1000000, 0.000084, 14, False),
        "settings",
    )
    bars, sub, days = load(a, rules, h, archive_close=True)
    check(digest(a.root / "quality.csv") == DATA_HASH, "price paths")
    quotes = levels(bars, seeds(a))
    check(list(quotes) == list(days), "dates")
    events = event_data(days, quotes, bars, sub)
    dist, stats = panels(quotes, events)
    check(len(stats) == 3 * 2 * 2 * 3 * 2 * 3 * 3, "path panel coverage")
    for r in stats:
        check(
            0 <= r["instant"] <= r["stopped"] <= r["n"]
            and r["target_first"] + r["lost_rebounds"]
            == r["hit"]
            <= r["touch"]
            <= r["n"]
            and r["neither"] >= 0,
            "event counts",
        )
    for k, rows in [
        ("quotes_fen", quotes.values()),
        ("events_fen", events),
        ("distribution", dist),
        ("paths", stats),
    ]:
        write(a.root / (k + ".csv"), rows)
    print(len(days), "sessions", len(stats), "path comparisons", flush=True)
    if os.environ["ATR_TASK"] == "accounts":
        from .atr_accounts import replay

        replay(a, rules, bars, sub, days, quotes)
    else:
        check(os.environ["ATR_TASK"] == "paths", "unknown task")
    root_hash(a.root)


if __name__ == "__main__":
    main(get_args())
