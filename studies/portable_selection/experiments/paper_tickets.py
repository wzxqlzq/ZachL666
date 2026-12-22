"""Compute conditional opening orders from prior close and pre-open terms only."""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from .paper_book import week, weekly, book
from .paper_feed import require, ANCHOR
from .common import read, write
from .paper_append import append, public


def permit(p, day):
    check = p.rules._check_day

    def valid(d):
        if d != day or d <= ANCHOR:
            return check(d)
        require(
            date.fromisoformat(d).isoformat() == d
            and date.fromisoformat(d).weekday() < 5,
            "unexpected day",
        )

    return patch.object(p.rules, "_check_day", valid)


def tickets(m, b, day, active, reference):
    # A fresh terms view has no OHLCV data for day. This function consumes the
    # disposable replay at the last close. No assumption of a same-auction sale.
    from cnfreeze.ashare.book import Terms
    import numpy as np

    i = b.i + 1
    assert day > m.v.days[b.i]
    b.i = i
    b.pool = b.pool[:i] + [set(active)]

    def get(s, j):
        assert j == i
        ref, st = reference[s]
        lo, hi = m.p.rules.limit_prices(s, day, ref, st)
        vols = m.v.px[s][:i, 4]
        vol = vols[vols > 0][-20:]
        assert len(vol) == 20
        return Terms(ref, lo, hi, bool(st), float(np.median(vol)))

    b.terms = SimpleNamespace(get=get)
    with permit(m.p, day):
        b.settle(date.fromisoformat(day), day)
        sells = b.sells_before_open(day)
        buys, _ = b.buys_before_open(day, b.account.marks)
        assert sum(x["reserved"] for x in buys) <= b.account.cash + 1e-5
        return sells + buys


def preview(m, b, picks):
    i = b.i
    d = date.fromisoformat(m.v.days[i]) + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    day = d.isoformat()
    active = (
        picks if week(day) == week(m.v.days[i]) else weekly(m, i + 1, day, m.live[i])
    )
    relevant = set(b.buys) | set(b.pending) | set(b.sells)
    terms = {
        s: (float(m.v.px[s][i, 3] or m.ref[s][i, 0]), int(m.ref[s][i, 1]))
        for s in relevant
    }
    return day, tickets(m, b, day, active, terms)


def rehearsal(root, m, pool, storage, feed):
    from .paper_book import MODES

    # Validate the daily append path without sharing any paper holdings.
    end = feed["days"][-1]
    prev = dict(
        feed,
        days=feed["days"][:-1],
        rows=[x for x in feed["rows"] if x["day"] < end],
        events=[x for x in feed["events"] if x["ex"] < end],
    )
    rows, vintage = public(storage / "067/public", prev, end)
    with permit(m.p, end):
        pkt = append(m.p, prev, end, rows, vintage, "rehearsal")
    assert sorted(pkt["rows"], key=str) == sorted(feed["rows"], key=str)

    def compare_events(events):
        return sorted(
            [{k: v for k, v in e.items() if k != "source"} for e in events],
            key=lambda x: (x["ex"], x["symbol"]),
        )

    assert compare_events(pkt["events"]) == compare_events(feed["events"])
    print("verified last session, paired feed + price limits")
    from copy import copy

    paired = []
    first = "2026-09-25"
    for mode in MODES:
        full = read(storage / "070" / (first + "_" + mode + "_orders.csv"))
        for target in sorted({x["day"] for x in full}):
            i = m.v.ix[target]
            limited = copy(m)
            limited.cal = m.cal[: i - 120]
            limited.v = copy(m.v)
            limited.v.days = m.v.days[:i]
            limited.v.px = {s: b[:i] for s, b in m.v.px.items()}
            # Access to the target day's opening price, high, low, close and
            # volume is removed from the book. Its daily calendar ends at T-1.
            from functools import partial, lru_cache

            limited.v.levels = lru_cache(None)(partial(m.p.Inputs.levels, limited.v))
            limited.ind = m.p.Signals(limited.v)
            limited.terms = m.p.CalendarTerms(
                limited.v, {s: a[:i] for s, a in m.ref.items()}
            )
            b, _ = book(limited, pool[:i], mode, first, False)
            refs = {
                s: (float(t[i, 0]), int(t[i, 1]))
                for s, t in m.ref.items()
                if s in b.trades or s in b.buys
            }
            orders = tickets(limited, b, target, pool[i], refs)
            for x, y in zip(
                orders, [x for x in full if x["day"] == target], strict=True
            ):
                assert all(str(v) == y[k] for k, v in x.items()), (x, y)
                paired.append(dict(mode=mode, asof=m.v.days[i - 1], **x))
    write(root / "preopen_check.csv", paired)
    print("matched pre-open fields", len(paired))
