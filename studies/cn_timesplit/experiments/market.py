from types import SimpleNamespace
from collections import defaultdict
from datetime import date, datetime, time
from bisect import bisect_right
from functools import lru_cache
from zoneinfo import ZoneInfo
import numpy as np
from .base import REF, read, load, check, digest, mount
from vnpy_research.data.actions import load_actions

MAIN = "30A-26-VH"


def init(data, early, extra, begin, end):
    check(early, "bfd058b69ca778c58318803567b8c0a30beb50ad75b53a657ececcd84e94a8a5")
    check(extra, "e04228b44fce06518d3c5f4c050ca59a44f3100e1c85e1528a65bbd371afcb97")
    p = mount()
    from cnfreeze.ashare import book
    from cnfreeze.ashare.retest import ReplayBook
    from cnfreeze.atr.profit import make_class
    from cnfreeze.ashare.pool_rights import RightsBook

    class Single(ReplayBook, p.PoolBook):
        def __init__(self, m, x, pol, pool):
            p.PoolBook.__init__(
                self,
                m.market,
                m.v,
                dict(pol, risks=[0.01]),
                pool,
                m.ind,
                m.terms,
                x,
                schedule=m.schedule,
            )
            self.p = pol

        def cash_claims(self, day):
            return RightsBook.cash_claims(self, day)

    base = load(early / "info.json")
    old = load(REF / "ledger/inputs.json")
    assert digest(data / "manifest.json") == old["manifest"]
    more = load(extra / "more.json")
    feed = load(REF / "live/feed.json")
    alldays = base["days"] + old["days"][120:] + feed["days"]
    lo = alldays.index(begin) - 120
    hi = alldays.index(end) + 1
    assert 0 <= lo < hi
    days = alldays[lo:hi]
    loc = {s: i for i, s in enumerate(days)}

    def checkday(d):
        if d not in loc:
            raise ValueError(d)

    p.rules._check_day = checkday
    p.rules._board = p.pool_board
    fields = defaultdict(dict)
    for r in read(early / "choices.csv") + read(REF / "weekly/choices.csv"):
        assert r["asof"] < r["week"]
        fields[r["universe"]][r["week"]] = frozenset(r["selected"].split(","))
    for k, f in [("D", "selections"), ("F", "TW8")]:
        for r in read(REF / f"historical/{f}.csv"):
            fields["CSI_" + k][r["effective"]] = frozenset(r["symbols"].split(","))
    for r in read(REF / "live/weeks.csv"):
        d = r["effective"]
        names = frozenset(r["chosen"].split(","))
        assert fields["CSI_n8"].get(d, names) == names
        fields["CSI_n8"][d] = names
    dates = load(early / "members.json")
    for r in read(data / "CN_membership.csv"):
        dates.setdefault(r["effective"], []).append(r["symbol"])
    dd = sorted(dates)
    snap = {d: frozenset(x) for d, x in dates.items()}
    assert all(len(s) == 300 for s in snap.values())
    live = [snap[dd[bisect_right(dd, d) - 1]] for d in days]
    pools = {}
    needed = set()
    for k, week in fields.items():
        active = frozenset()
        pool = []
        for i, d in enumerate(days):
            if d in week:
                active = week[d]
            if k.startswith("CSI_"):
                active = active & live[i]
            pool.append(active if i >= 120 else frozenset())
            if i >= 120:
                needed.update(active)
        pools[k] = pool
    px = {}
    refs = {}
    oldbars = np.load(REF / "ledger/bars.npy", mmap_mode="r")
    oldrefs = np.load(REF / "ledger/reference.npy", mmap_mode="r")
    mb = np.load(extra / "more.npz")["px"]
    start = len(base["days"])
    if lo < start:
        ea = np.load(early / "early.npz")["px"]
    for s in sorted(needed):
        q = np.zeros((len(days), 5))
        z = np.zeros((len(days), 2))
        px[s] = q
        refs[s] = z

        def assign(raw, a, q=q, z=z):
            b = min(hi, a + len(raw))
            k = max(lo, a)
            if b > k:
                f = raw[k - a : b - a]
                r = slice(k - lo, b - lo)
                q[r, :4] = f[:, :4] / 100
                q[r, 4] = f[:, 6]
                z[r, 0] = f[:, 4] / 100
                z[r, 1] = f[:, 5]

        if s in more["names"]:
            assign(mb[more["names"].index(s)], start - 120)
        if s in old["symbols"]:
            j = old["symbols"].index(s)
            k = max(lo, start - 120)
            b = min(hi, len(alldays) - 3)
            if b > k:
                q[k - lo : b - lo] = oldbars[j, k - start + 120 : b - start + 120]
                z[k - lo : b - lo] = oldrefs[j, k - start + 120 : b - start + 120]
        if lo < start and s in base["symbols"]:
            assign(ea[base["symbols"].index(s)], 0)
        assert np.any(q[:, 4]), s
    for r in feed["rows"]:
        s = r["symbol"]
        d = r["day"]
        if d in loc and s in px:
            px[s][loc[d]] = [r[f] for f in ("open", "high", "low", "close", "volume")]
            refs[s][loc[d]] = [r["preclose"], r["st"]]
    v = SimpleNamespace(days=days, ix=loc, px=px, events=defaultdict(dict))
    schedule = defaultdict(dict)
    for s, d in more["ends"].items():
        if s in px and begin <= d <= end:
            i = np.searchsorted(days, d)
            if i < len(days) and not px[s][i:, 4].any():
                day = days[i]
                schedule[day][s] = dict(
                    symbol=s,
                    end_exclusive=day,
                    settlement=day,
                    terminal_type="unresolved",
                    ratio="",
                    recovery="",
                )
    for r in read(data / "CN_securities.csv"):
        d = r["end_exclusive"]
        s = r["symbol"]
        if s in px and begin <= d <= end and d in loc:
            schedule[d][s] = r
    for r in read(extra / "cn_actions.csv"):
        if r["symbol"] in px and r["ex"] in loc:
            v.events[r["symbol"]][loc[r["ex"]]] = r
    actions = load_actions(
        extra, set(px), date.fromisoformat(days[0]), date.fromisoformat(end)
    )
    market = SimpleNamespace(
        actions=actions,
        terminals={date.fromisoformat(k): set(x) for k, x in schedule.items()},
    )
    tz = ZoneInfo("Asia/Shanghai")
    cal = []
    for i, d in enumerate(days[120:], 120):
        dt = date.fromisoformat(d)
        cal.append((i, d, dt, datetime.combine(dt, time(9, 30), tz), p.Quotes(px, i)))
    ready = {w: {} for w in (45, 55, 65)}
    for s, b in px.items():
        for w in ready:
            ready[w][s] = possible_breakout(b, v.events.get(s, {}), w)

    @lru_cache(85000)
    def level(s, i, w, n):
        if w == 55 and n == 20:
            return p.Inputs.levels(v, s, i)
        raw = v.px[s]
        t = np.flatnonzero(raw[:i, 4])[-w:]
        assert len(t) == w
        values = raw[t, 1:4].copy()
        for j, e in sorted(v.events[s].items()):
            if t[0] < j <= i:
                for k in np.flatnonzero(t < j):
                    values[k] = [
                        round(float(x) * float(e["multiplier"]), 10) for x in values[k]
                    ]
        h, low, c = values.T
        tr = np.maximum(h[-n:], c[-n - 1 : -1]) - np.minimum(low[-n:], c[-n - 1 : -1])
        return float(h.max()), float(low[-20:].min()), sum(map(float, tr)) / n

    signals = p.Signals(v)
    terms = book.CalendarTerms(v, refs)
    terms.get = lru_cache(24000)(terms._get)
    return SimpleNamespace(
        p=p,
        v=v,
        cal=cal,
        ind=signals,
        terms=terms,
        market=market,
        pools=pools,
        live=live,
        schedule=schedule,
        Single=Single,
        Profit=make_class(p),
        level=level,
        ready=ready,
        first=begin,
        days=days[120:],
        policy=load(REF / "live/rules.json")["policy"],
        pool=pools["CSI_n8"],
    )


def possible_breakout(bars, events, lookback):
    """A prior high at or above this close rules out a breakout.
    Screen only against highs since the last change of units. No approximate
    conversion or rounded comparison enters this optimization.
    """
    traded = np.flatnonzero(bars[:, 4] > 0)
    indices = np.zeros(len(bars), dtype=bool)
    if len(traded) <= lookback:
        return indices
    at = traded[lookback:]
    prices = bars[traded, 1]
    highs = np.lib.stride_tricks.sliding_window_view(prices[:-1], lookback).max(axis=1)
    mask = bars[at, 3] > highs
    if events:
        changes = np.zeros(len(bars), int)
        changes[list(events)] = 1
        t = changes.cumsum()
        different = t[at] != t[traded[:-lookback]]
        # On ex days, or for lookbacks crossing an ex date, use the original full calculation.
        mask |= different
    indices[at] = mask
    return indices
