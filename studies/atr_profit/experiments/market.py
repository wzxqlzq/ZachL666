"""Assemble the fixed 30A-26-VH_n8 calendar from the private snapshots."""

import csv
import json
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, time
from functools import lru_cache, partial
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np

from studies.manage import digest


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def _membership(data, days):
    changes = defaultdict(set)
    for row in _rows(data / "CN_membership.csv"):
        changes[row["effective"]].add(row["symbol"])
    dates = sorted(changes)
    snapshots = [frozenset()] + [frozenset(changes[d]) for d in dates]
    return [snapshots[bisect_right(dates, d)] for d in days]


def _pool(version, days, live):
    old = {
        r["week"]: (r["asof"], r["selected"])
        for r in _rows(version / "choices.csv")
        if r["universe"] == "CSI_n8"
    }
    updated = {
        r["effective"]: (r["asof"], r["chosen"]) for r in _rows(version / "weeks.csv")
    }
    overlap = old.keys() & updated.keys()
    assert (len(old), len(updated), len(overlap)) == (498, 50, 37)
    assert all(old[d] == updated[d] for d in overlap)
    weeks = old | updated
    assert len(weeks) == 511 and weeks.keys() <= set(days[120:])
    pool, active = [], frozenset()
    for i, (d, members) in enumerate(zip(days, live, strict=True)):
        if d in weeks:
            asof, selected = weeks[d]
            assert asof == days[i - 1] < d
            active = frozenset(selected.split(","))
            assert len(active) == 8
        # An intraweek deletion remains ineligible until a new weekly selection.
        active = active & members
        pool.append(active)
    return pool


def make_market(ref, data, p):
    """Build frozen quotes, membership and dated entitlements without any writes."""
    if not __debug__:
        raise RuntimeError("Market input checks require Python assertions")
    ledger, version = ref / "ledger_v1", ref / "v1"
    base = json.loads((ledger / "inputs.json").read_bytes())
    feed = json.loads((version / "feed.json").read_bytes())
    assert digest(data / "manifest.json") == base["manifest"]
    assert digest(ledger / "bars.npy") == base["bar_sha"]
    assert base["days"][-1] == "2026-12-16"
    assert feed["days"] == ["2026-12-17", "2026-12-18", "2026-12-21"]
    days = base["days"] + feed["days"]
    assert len(days) == 2540 and sorted(set(days)) == days
    assert days[120] == "2017-01-03"
    live = _membership(data, days)
    pool = _pool(version, days, live)

    symbols = base["symbols"]
    n = len(base["days"])
    raw = np.load(ledger / "bars.npy", mmap_mode="r")
    refbar = np.load(ledger / "reference.npy", mmap_mode="r")
    assert raw.shape == (len(symbols), n, 5)
    assert refbar.shape == (len(symbols), n, 2)
    extra = {(r["symbol"], r["day"]): r for r in feed["rows"]}
    assert len(extra) == len(feed["rows"]) == 900
    assert len(live[n - 1]) == 300 and live[n - 1] <= set(symbols)
    for i, d in enumerate(feed["days"], n):
        assert live[i] == live[n - 1]
        assert all((s, d) in extra for s in live[i])

    fields = ("open", "high", "low", "close", "volume", "preclose", "st")
    px, refs = {}, {}
    for j, s in enumerate(symbols):
        tail = np.zeros((len(feed["days"]), 7))
        for k, d in enumerate(feed["days"]):
            if (s, d) in extra:
                tail[k] = [extra[s, d][field] for field in fields]
        px[s] = np.vstack((raw[j], tail[:, :5]))
        refs[s] = np.vstack((refbar[j], tail[:, 5:]))
    assert set().union(*pool) <= px.keys()

    ix = {d: i for i, d in enumerate(days)}
    events = defaultdict(dict)
    for row in _rows(data / "cn_actions.csv"):
        if row["symbol"] in px and row["ex"] in ix and ix[row["ex"]] < n:
            events[row["symbol"]][ix[row["ex"]]] = row
    additions = list(_rows(version / "events.csv"))
    assert additions == [
        {k: str(value) for k, value in e.items()} for e in feed["events"]
    ]
    for row in additions:
        assert row["ex"] in feed["days"]
        events[row["symbol"]][ix[row["ex"]]] = row
    actions = p.load_actions(
        data, set(symbols), date.fromisoformat(days[0]), date.fromisoformat(days[n - 1])
    )
    actions.update(
        p.load_actions(
            version,
            set(symbols),
            date.fromisoformat(days[n]),
            date.fromisoformat(days[-1]),
            "events.csv",
        )
    )
    v = SimpleNamespace(
        days=days,
        ix=ix,
        px=px,
        events=events,
        ready={s: np.cumsum(b[:, 4] > 0) > 55 for s, b in px.items()},
    )
    v.levels = lru_cache(140000)(partial(p.Inputs.levels, v))
    cal = []
    tz = ZoneInfo("Asia/Shanghai")
    for i, day in enumerate(days[120:], 120):
        dt = date.fromisoformat(day)
        stamp = datetime.combine(dt, time(9, 30), tz)
        cal.append((i, day, dt, stamp, p.Quotes(px, i)))
    return SimpleNamespace(
        v=v,
        cal=cal,
        ind=p.Signals(v),
        terms=p.CalendarTerms(v, refs),
        market=SimpleNamespace(actions=actions, terminals={}),
        pool=pool,
        live=live,
    )
