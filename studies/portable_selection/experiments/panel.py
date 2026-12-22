"""Create weekly feature panels separately from the forward diagnostic labels."""

from datetime import date
from collections import defaultdict
from types import SimpleNamespace
from numpy.lib.stride_tricks import sliding_window_view
import os
import duckdb
import numpy as np
from ..strategies.cap import features
from .common import LIMIT, read, load, seal

SOURCE = "bc6beba08fb2447b99055aa3b094a0a5815a3a496a6994923f546a40e59a357c"


def raw(root):
    assert seal(root) == SOURCE
    meta = load(root / "source_data.json")
    grid = np.load(root / "cash.npy", mmap_mode="r")
    return meta, grid


def presence(data, market, days):
    live = defaultdict(set)
    for x in read(data / (market + "_membership.csv")):
        live[x["effective"]].add(x["symbol"])
    dates = sorted(live)
    return [live[max((date for date in dates if date <= d), default="")] for d in days]


def official(data, market):
    members = read(data / (market + "_membership.csv"))
    tickers = sorted({t["symbol"] for t in members})
    sessions = [t["day"] for t in read(data / (market + "_sessions.csv"))]
    src = str(data / (market + ".parquet"))
    with duckdb.connect(
        config={
            "threads": 1,
            "memory_limit": "125MB",
            "temp_directory": os.environ["TMPDIR"],
        }
    ) as con:
        warm = con.execute(
            "select distinct d from read_parquet(?) where d < '2017-01-03' order by d desc limit 120",
            [src],
        ).fetchall()
        days = [str(row[0]) for row in reversed(warm)] + sessions
        assert len(warm) == 120
        loc = {d: i for i, d in enumerate(days)}
        codes = {s: i for i, s in enumerate(tickers)}
        arr = np.zeros((len(days), len(tickers), 4))
        cur = con.execute(
            """select symbol,cast(d as varchar),o,h,l,c from read_parquet(?)
            where d>=?::date and quality not in ('suspended','no_volume','quarantine') and v>0""",
            [src, days[0]],
        )
        while rows := cur.fetchmany(8192):
            for s, d, o, h, low, c in rows:
                if s not in codes:
                    continue
                j, k = loc[d], codes[s]
                assert not arr[j, k, 3]
                arr[j, k] = (
                    [round(x, 2) for x in (o, h, low, c)]
                    if market == "CN"
                    else (o, h, low, c)
                )
    events = defaultdict(list)
    for r in read(data / (market.lower() + "_actions.csv")):
        if r["ex"] in loc:
            events[r["symbol"]].append((loc[r["ex"]], float(r["multiplier"])))
    ended = {
        r["symbol"]: r["end_exclusive"]
        for r in read(data / (market + "_securities.csv"))
    }
    return days, tickers, arr, events, ended


def eligible_weeks(days):
    weeks = [date.fromisoformat(d).isocalendar()[:2] for d in days]
    return np.array(
        [j for j in range(120, len(days)) if j == 120 or weeks[j] != weeks[j - 1]]
    )


def prepare_windows(prices, events, ends):
    # Compute each window in its own as-of price unit. No adjustment with later events.
    idx = ends[:, None] + np.arange(-99, 1)
    window = prices[idx].copy()
    for pos, factor in events:
        active = (ends >= pos) & (ends - 99 < pos)
        if not active.any():
            continue
        affected = active[:, None] & (idx < pos)
        values = window[affected]
        unique, inverse = np.unique(values, return_inverse=True)
        rounded = np.array([round(float(x) * factor, 10) for x in unique])
        window[affected] = rounded[inverse].reshape(values.shape)
    return features(*(np.ascontiguousarray(window[:, :, k]) for k in range(3)))


def aligned(n, ts, close, adj):
    ret = np.full(n, np.nan)
    valid = np.flatnonzero(np.diff(ts) == 1) + 1
    prev = close.copy()
    for pos, m in adj:
        if 0 < pos < len(close):
            prev[pos - 1] = round(float(prev[pos - 1]) * m, 10)
    ret[ts[valid]] = close[valid] / prev[valid - 1] - 1
    return ret


def new_panel(days, names, market, members, ends):
    starts = eligible_weeks(days)
    shape = (len(starts), len(names))
    nxt = np.r_[starts[1:], len(days)]
    ix = np.arange(len(days))
    return SimpleNamespace(
        days=days,
        names=np.asarray(names),
        market=market,
        member=members,
        ends=ends,
        starts=starts,
        nxt=nxt,
        stop=int(np.searchsorted(days, LIMIT, side="right")),
        by_week=starts.searchsorted(ix, side="right") - 1,
        scores=np.full((*shape, 3), np.nan),
        liquidity=np.zeros(shape),
        st=np.zeros(shape, bool),
        ret=np.full((len(names), len(days)), np.nan),
        flags=np.zeros((3, *shape), np.uint8),
        returns=np.full((3, *shape), np.nan),
        breakout=np.full(shape, -1, np.int16),
        stale=np.zeros((3, *shape), bool),
        stopped=np.zeros((3, *shape), bool),
    )


def identify(ts, px, events, weeks, reference=None):
    positions = np.searchsorted(ts, weeks - 1)
    ok = (positions >= 99) & (positions < len(ts))
    ok[ok] &= ts[positions[ok]] == weeks[ok] - 1
    w = np.flatnonzero(ok)
    j = positions[ok]
    if not len(w):
        return None
    if reference is not None:
        ratio = reference[1:] / px[:-1, 3]
        actions = [(int(t + 1), float(ratio[t])) for t in np.flatnonzero(ratio != 1)]
    else:
        actions = [(int(ts.searchsorted(i)), m) for i, m in sorted(events)]
    adj = np.ones(len(ts))
    for pos, f in actions:
        if 0 < pos < len(ts):
            adj[pos] *= f
    scale = np.cumprod(adj)
    assert np.isfinite(scale).all() and scale.min() > 0
    if reference is None:
        f = prepare_windows(px[:, 1:], actions, j)
    else:
        z = px[:, 1:] / scale[:, None]
        f = features(
            *(
                np.ascontiguousarray(sliding_window_view(z[:, i], 100)[j - 99])
                for i in range(3)
            )
        )
    return w, j, f, actions, scale


def opening(s, ix, op, ref, st, cut):
    # Exact whole-fen arithmetic for non-ST buy screens. Reference limit uses half up.
    pct = (
        20
        if s.startswith("688")
        else np.where(ix >= cut, 20, 10)
        if s.startswith("30")
        else 10
    )
    upper = np.maximum(ref + 1, (ref * (100 + pct) + 50) // 100)
    lower = np.maximum(1, np.minimum(ref - 1, (ref * (100 - pct) + 50) // 100))
    eligible = (op >= lower) & (op < upper) & (ref > 0) & (st == 0)
    return eligible.astype("u1") + (eligible & (op <= ref * 102 // 100)).astype("u1")


def label(p, k, kind, w, entry, ts, px, index, terms, terminal):
    horizon = 60 if kind == 1 else 20
    end = entry + horizon - 1
    pos = np.searchsorted(ts, entry)
    ok = (end < p.stop) & (pos < len(ts))
    ok[ok] &= ts[pos[ok]] == entry[ok]
    pos = pos[ok]
    w = w[ok]
    entry = entry[ok]
    end = end[ok]
    j = ts.searchsorted(end, side="right") - 1
    ret = index[j] / index[pos] * (px[pos, 3] / px[pos, 0]) - 1
    p.returns[kind, w, k] = ret
    p.stale[kind, w, k] = ts[j] != end
    p.stopped[kind, w, k] = end >= terminal
    if terms is None:
        p.flags[kind, w, k] = 1
    else:
        st, reference, cut = terms
        op = np.rint(px[pos, 0] * 100).astype("i8")
        p.flags[kind, w, k] = opening(
            p.names[k], entry, op, reference[entry].astype("i8"), st[entry], cut
        )


def add(p, k, ts, px, events, amount, terms, wide):
    if len(ts) < 100:
        return
    close = px[:, 3]
    inp = identify(ts, px, events, p.starts, terms[1][ts] / 100 if wide else None)
    if inp is None:
        return
    w, j, f, actions, scale = inp
    p.scores[w, k] = f
    if wide:
        p.liquidity[w, k] = np.median(sliding_window_view(amount, 60)[j - 59], axis=1)
        p.st[w, k] = terms[0][p.starts[w] - 1] != 0
    p.ret[k] = aligned(len(p.days), ts, close, actions)
    end = p.ends.get(p.names[k])
    terminal = int(np.searchsorted(p.days, end)) if end else len(p.days)
    index = close / scale
    for kind in (0, 1):
        label(p, k, kind, w, p.starts[w], ts, px, index, terms, terminal)
    high = sliding_window_view(px[:, 1] / scale, 55)[:-1].max(axis=1)
    triggers = ts[55:][index[55:] > high * (1 + 1e-12)]
    sel = p.by_week[triggers]
    valid = (sel >= 0) & (triggers + 1 < p.nxt[sel])
    weeks, first = np.unique(sel[valid], return_index=True)
    entry = triggers[valid][first] + 1
    p.breakout[weeks, k] = entry
    label(p, k, 2, weeks, entry, ts, px, index, terms, terminal)


def build(data, area, meta, bars):
    wide = area == "WIDE"
    market = "US" if area == "NDX" else "CN"
    if wide:
        days = meta["days"]
        names = meta["names"]
        ends = dict(zip(names, meta["ended"], strict=True))
    else:
        days, names, arr, events, ends = official(data, market)
    p = new_panel(days, names, market, presence(data, market, days), ends)
    cut = int(np.searchsorted(days, "2020-08-24"))
    if market == "CN":
        assert days[: len(meta["days"])] == meta["days"]
    lookup = {s: k for k, s in enumerate(meta["names"])}
    for k, s in enumerate(names):
        terms = None
        if market == "CN":
            if s == "689009.SSE":
                assert wide
                continue
            b = bars[:, lookup[s]]
            terms = (b["st"], b["p"], cut)
        if wide:
            ts = np.flatnonzero(b["c"])
            x = b[ts]
            px = np.column_stack([x[col] for col in "ohlc"]) / 100
            add(p, k, ts, px, [], x["amt"], terms, True)
        else:
            ts = np.flatnonzero(arr[:, k, 3])
            add(p, k, ts, arr[ts, k], events[s], None, terms, False)
        if k % 1000 == 0:
            print("processed", area, k, "of", len(names), flush=True)
    return p
