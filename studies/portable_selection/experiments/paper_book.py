"""Replay exactly the frozen single-entry CN ledger and expose its close decisions."""

import sys
import json
from datetime import date, datetime, time
from zoneinfo import ZoneInfo
from functools import partial, lru_cache
from collections import defaultdict
from types import SimpleNamespace
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
import numpy as np
from vnpy_research.data.actions import load_actions
from studies.manage import digest
from .common import guard, ROOT, seal, read, load, write, PIT_SHA, LIMIT
from .panel import presence
from .paper_feed import LAUNCH, ANCHOR, PINS, require
from .paper_stress import KEY
from .transfer_replay import verify_order
from .cn_analysis import MODES
from ..strategies.paper_rank import weekly_eight

FEED = "ac270c046aec0b870f4c15adadc0f4327ad3af5537d91e113883765324422c4f"
TZ = ZoneInfo("Asia/Shanghai")


def setup(storage, data):
    if not __debug__:
        raise RuntimeError("Assertions are required")
    assert (
        storage.resolve() == ROOT.resolve()
        and digest(data / "manifest.json") == PIT_SHA
    )
    for k in ["008", "050", "057", "063"]:
        require(seal(storage / k) == PINS[k], f"changed input {k}")
    require(load(storage / "063/gate.json")["ok"], "admission failed")
    sys.path.insert(0, str(storage / "008"))
    from cnfreeze.ashare import pool_replay as p

    return p


def make_market(root, data, p, feed, from_day):
    lock = ROOT / "reference/cn_ledger_v1"
    info = load(lock / "inputs.json")
    old = info["days"]
    start = old.index(from_day)
    begin = start - 120
    assert begin > 0 and old[-1] == ANCHOR and feed["days"][0] > ANCHOR
    days = old[begin:] + feed["days"]
    live = presence(data, "CN", days)
    ids = {d: i for i, d in enumerate(days)}
    assert sorted(ids) == days
    codes = sorted(set().union(*live[120:]))
    extra = {(x["day"], x["symbol"]): x for x in feed["rows"]}
    px, ref = {}, {}
    bars = np.load(lock / "bars.npy", mmap_mode="r")
    terms = np.load(lock / "reference.npy", mmap_mode="r")
    for s in codes:
        j = info["symbols"].index(s)
        raw = np.zeros((len(days), 7))
        raw[: len(old) - begin, :5] = bars[j, begin:]
        raw[: len(old) - begin, 5:] = terms[j, begin:]
        for d in feed["days"]:
            if (d, s) not in extra:
                assert s not in live[ids[d]]
                continue
            row = extra[d, s]
            raw[ids[d]] = [
                row[k]
                for k in ("open", "high", "low", "close", "volume", "preclose", "st")
            ]
        px[s] = raw[:, :5]
        ref[s] = raw[:, 5:]
    v = SimpleNamespace(
        days=days,
        ix=ids,
        px=px,
        events=defaultdict(dict),
        ready={s: np.cumsum(b[:, 4] > 0) > 55 for s, b in px.items()},
    )
    v.levels = lru_cache(None)(partial(p.Inputs.levels, v))
    for row in read(data / "cn_actions.csv") + feed["events"]:
        if row["symbol"] in px and row["ex"] in ids:
            v.events[row["symbol"]][ids[row["ex"]]] = row
    actions = load_actions(
        data, set(codes), date.fromisoformat(days[0]), date.fromisoformat(ANCHOR)
    )
    write(root / "events.csv", feed["events"])
    actions.update(
        load_actions(
            root,
            set(codes),
            date.fromisoformat(feed["days"][0]),
            date.fromisoformat(days[-1]),
            "events.csv",
        )
    )
    h = SimpleNamespace(actions=actions, terminals={})
    prices = p.CalendarTerms(v, ref)
    calendar = []
    for i, d in enumerate(days[120:], 120):
        dt = date.fromisoformat(d)
        calendar.append(
            (i, d, dt, datetime.combine(dt, time(9, 30), TZ), p.Quotes(px, i))
        )
    return SimpleNamespace(
        p=p,
        v=v,
        ref=ref,
        terms=prices,
        cal=calendar,
        live=live,
        market=h,
        ind=p.Signals(v),
    )


def week(d):
    return date.fromisoformat(d).isocalendar()[:2]


def weekly(m, i, d, members):
    # Days after the previous close are inaccessible to the scorer.
    v = m.v
    return weekly_eight(
        v.days[:i],
        d,
        members,
        {s: v.px[s][:i] for s in members},
        {s: m.ref[s][:i, 0] for s in members},
        {s: m.ref[s][i - 1, 1] for s in members},
    )


def build_pool(m, root):
    past = {
        x["week"]: x["selected"].split(",")
        for x in read(ROOT / "050/choices.csv")
        if x["universe"] == "CSI_n8"
    }
    legacy = {
        x["effective"]: set(x["symbols"].split(","))
        for x in read(ROOT / "reference/cap80_v1/selections.csv")
    }
    schedule = [frozenset()] * 120
    log = []
    picks = []
    for i, d, *_ in m.cal:
        cutoff = m.v.days[i - 1]
        if week(d) != week(cutoff):
            picks = weekly(m, i, d, m.live[i])
            log.append(
                dict(
                    effective=d,
                    asof=cutoff,
                    chosen=",".join(picks),
                    matches_n8=(picks == past[d] if d in past else ""),
                    in_previous10=(set(picks) <= legacy[d] if d in legacy else ""),
                )
            )
            require(len(set(picks)) == 8, "invalid weekly ranking")
        picks = [s for s in picks if s in m.live[i]]
        schedule.append(frozenset(picks))
    write(root / "weeks.csv", log)
    print(
        "weeks",
        len(log),
        "ordered matches",
        sum(x["matches_n8"] is True for x in log),
        "outside old ten",
        sum(x["in_previous10"] is False for x in log),
    )
    assert all(
        x["matches_n8"] is not False and x["in_previous10"] is not False for x in log
    )
    return schedule, picks


def observe(m, picks, names):
    i = len(m.v.days) - 1
    out = []
    for rank, s in enumerate(picks, 1):
        b = m.v.px[s][i]
        high, _, n = m.v.levels(s, i)
        close = float(b[3])
        out.append(
            dict(
                day=m.v.days[i],
                rank=rank,
                symbol=s,
                name=names[s],
                close=close,
                prior55_high=high,
                distance_pct=(high / close - 1) * 100 if close else "",
                atr20_prior=n,
                breakout=bool(b[4] > 0 and close > high and n > 0),
            )
        )
    return out


def book(m, pool, mode, first, live):
    p, v = m.p, m.v
    t = load(ROOT / "063/spec.json")[KEY]
    series = [
        row if d >= first else frozenset() for d, row in zip(v.days, pool, strict=True)
    ]

    class Book(p.PoolBook):
        peak = p.INITIAL
        halt = ""

        def buys_before_open(self, day, marks, quotes=None):
            self.peak = max(self.peak, self.prev)
            if live and mode == "guard02" and self.prev <= 0.70 * self.peak:
                self.halt = self.halt or v.days[self.i - 1]
            if self.halt:
                self.buys.clear()
            return super().buys_before_open(day, marks, quotes)

    b = Book(
        m.market,
        v,
        t["policy"],
        series,
        m.ind,
        m.terms,
        p.executions("CN")[mode],
        schedule={},
        risk=t["risk"],
    ).run(m.cal)
    check = p.audit(v, b.daily, b.orders, {})
    assert not b.frozen
    for x in b.orders:
        if x["side"] == "BUY":
            p._breakout(v, series, x)
            verify_order(v, x, 55, 20, 2.0)
    assert not any(x["day"] <= first for x in b.orders)
    if live and mode == "guard02" and b.prev <= 0.70 * b.peak:
        b.halt = b.halt or v.days[-1]
    if b.halt:
        b.buys.clear()
    return b, check


def stats(b, first):
    nav = np.array([b.p["initial"]] + [r["nav"] for r in b.daily if r["day"] >= first])
    end = nav[-1]
    return dict(
        days=len(nav) - 1,
        nav=end,
        total=end / nav[0] - 1,
        mdd=float((1 - nav / np.maximum.accumulate(nav)).max()),
        buys=sum(x["side"] == "BUY" and x["qty"] > 0 for x in b.orders),
        closed=sum(bool(x["exit"]) for x in b.done),
        held=len(b.trades),
        paused=b.halt,
        fills=sum(x["qty"] > 0 for x in b.orders),
        attempts=len(b.orders),
    )


def history_match(b, mode):
    key = f"base_2026_CSI_{KEY}_{mode}"
    base = ROOT / "057"
    with np.load(base / "curves.npz") as z:
        v = [x["nav"] for x in b.daily if x["day"] <= LIMIT]
        assert np.array_equal(z[key][-len(v) :], v), mode
    row = next(x for x in read(base / "accounts.csv") if x["tag"] == key)
    orders = [x for x in b.orders if x["day"] <= LIMIT]
    assert (
        sha256(json.dumps(orders, sort_keys=True, default=str).encode()).hexdigest()
        == row["order_sha"]
    )
    print("matched", mode, len(v), len(orders))


def inputs(root, m, feed):
    old = m.p.rules._check_day
    extra = set(feed["days"])

    def calendar_guard(day):
        if day not in extra:
            return old(day)
        require(
            day in m.v.ix
            and date.fromisoformat(day).isoformat() == day
            and day > ANCHOR,
            "invalid extension",
        )

    return patch.object(m.p.rules, "_check_day", calendar_guard)


def simulate(root, storage, data):
    guard(root)
    p = setup(storage, data)
    assert seal(storage / "069") == FEED
    feed = load(storage / "069/feed.json")
    m = make_market(root, data, p, feed, "2026-01-05")
    pool, picks = build_pool(m, root)
    watch = observe(m, picks, feed["names"])
    write(root / "watch.csv", watch)
    print("signals", sum(x["breakout"] for x in watch))
    summary = []
    with patch.object(p.rules, "_board", p.pool_board), inputs(root, m, feed):
        for first in ("2026-01-05", "2026-09-25", LAUNCH):
            for mode in MODES:
                b, audit = book(m, pool, mode, first, False)
                key = first + "_" + mode
                if first == "2026-01-05":
                    history_match(b, mode)
                if b.orders:
                    write(root / (key + "_orders.csv"), b.orders)
                write(
                    root / (key + "_daily.csv"),
                    [x for x in b.daily if x["day"] >= first],
                )
                summary.append(
                    dict(
                        first=first,
                        mode=mode,
                        **stats(b, first),
                        max_error=audit["max_error"],
                    )
                )
    write(root / "checks.csv", summary)


if __name__ == "__main__":
    simulate(*map(Path, sys.argv[1:]))
