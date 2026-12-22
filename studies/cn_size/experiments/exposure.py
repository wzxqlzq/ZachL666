"""Volatility comparisons and independent price-only exits. Never changes the five accounts."""

from collections import defaultdict
from statistics import median

import numpy as np
from common import close, read, save, sha, sql

from vnpy_research.data.actions import load_actions


def labels(a):
    names = {}
    hashes = []
    for f in sorted((a.names).glob("*.csv"), reverse=True):
        hashes.append(dict(source=str(f), sha256=sha(f)))
        for r in read(f):
            if r.get("code_name") and r.get("code"):
                ex, code = r["code"].split(".")
                names.setdefault(
                    code + (".SSE" if ex == "sh" else ".SZSE"), r["code_name"]
                )
    save(a.run / "name_sources.csv", hashes)
    return names


def cross_section(a, h, m, plan):
    # As-of-week ATR and volatility include the last known close; missing bars never substituted by future bars.
    dates = h.dates
    idx = h.idx
    members = {w: set(m.eligible(w)) for w in plan}
    assert all(len(r) == 300 for r in members.values())
    symbols = sorted(set.union(*members.values()))
    acts = load_actions(a.data, set(symbols), dates[0], dates[-1])
    adjustments = defaultdict(list)
    for d, es in acts.items():
        if d in idx:
            for e in es:
                adjustments[e.symbol].append((idx[d], e.multiplier))
    targets = defaultdict(list)
    for w, p in plan.items():
        for s in members[w]:
            targets[s].append((w, idx[p.as_of], s in p.symbols))
    stats = defaultdict(lambda: [[], [], [], []])
    with sql.connect(
        config={
            "threads": "1",
            "memory_limit": "80MB",
            "temp_directory": str(a.run / "tmp"),
        }
    ) as db:
        for i in range(0, len(symbols), 80):
            block = symbols[i : i + 80]
            si = {s: j for j, s in enumerate(block)}
            values = np.zeros((len(block), len(dates), 3))
            qr = db.execute(
                "select symbol,d,h,l,c from read_parquet(?) where d between ? and ? and symbol in (select unnest(?)) and quality not in ('suspended','no_volume','quarantine')",
                [str(a.data / "CN.parquet"), dates[0], dates[-1], block],
            )
            while rows := qr.fetchmany(4096):
                for s, d, hi, lo, c in rows:
                    values[si[s], idx[d]] = (round(hi, 2), round(lo, 2), round(c, 2))
            for s, z in zip(block, values, strict=True):
                adj = np.ones(len(dates))
                for j, f in adjustments[s]:
                    adj[j] *= f
                adj = adj.cumprod()
                valid = np.flatnonzero(z[:, 2] > 0)
                if len(valid) < 21:
                    continue
                high, low, c = (z[valid] / adj[valid, None]).T
                tr = np.maximum(high[1:], c[:-1]) - np.minimum(low[1:], c[:-1])
                atr = np.convolve(tr, np.ones(20) / 20, "valid")
                vol = np.lib.stride_tricks.sliding_window_view(
                    c[1:] / c[:-1] - 1, 20
                ).std(axis=-1, ddof=1)
                for w, end, pick in targets[s]:
                    q = int(np.searchsorted(valid, end, side="right")) - 1
                    if q < 20:
                        continue
                    ap = 100 * atr[q - 20] / c[q]
                    vp = 100 * vol[q - 20]
                    stats[w][0].append(ap)
                    stats[w][1].append(vp)
                    if pick:
                        stats[w][2].append(ap)
                        stats[w][3].append(vp)
    out = []
    for w, (av, v, ap, p) in sorted(stats.items()):
        out.append(
            dict(
                week=w.isoformat(),
                asof=plan[w].as_of.isoformat(),
                universe=len(av),
                selected=len(ap),
                atr_all=median(av),
                atr_pick=median(ap),
                vol_all=median(v),
                vol_pick=median(p),
                atr_lower=int(median(ap) < median(av)),
                vol_lower=int(median(p) < median(v)),
            )
        )
    assert len(out) == 510
    save(a.run / "weekly_volatility.csv", out)
    return out


class Paths:
    def __init__(self, h, plan):
        self.h = h
        self.idx = {d.isoformat(): i for d, i in h.idx.items()}
        self.dates = list(self.idx)
        self.acts = {
            (v.symbol, h.idx[d]): v
            for d, ls in h.actions.items()
            if d in h.idx
            for v in ls
        }
        self.technical = {}
        self.floor = {}
        self.cache = {}
        # Build observations once for all five account paths, independently of cash and holdings.
        selected = defaultdict(set)
        for d in h.sessions:
            if d in plan:
                active = plan[d].symbols
            for s in active:
                selected[s].add(h.idx[d])
        for s, view in h.daily.items():
            window = []
            lows = {}
            for j, (op, hi, lo, c, v) in enumerate(view.data):
                ev = self.acts.get((s, j))
                if ev:
                    window = [
                        tuple(round(x * ev.multiplier, 10) for x in bar)
                        for bar in window
                    ]
                if not v:
                    continue
                if len(window) >= 20:
                    lows[j] = min(t[1] for t in window[-20:])
                if j in selected[s] and len(window) >= 55:
                    high = max(t[0] for t in window)
                    if c > high:
                        atr = (
                            sum(
                                max(
                                    b[0] - b[1],
                                    abs(b[0] - prev[2]),
                                    abs(b[1] - prev[2]),
                                )
                                for prev, b in zip(window[-21:-1], window[-20:])
                            )
                            / 20
                        )
                        if atr > 0:
                            self.technical[s, self.dates[j]] = dict(
                                symbol=s,
                                signal=self.dates[j],
                                price=float(c),
                                atr=atr,
                                atr_pct=100 * atr / c,
                                channel=high,
                            )
                window.append((float(hi), float(lo), float(c)))
                window = window[-55:]
            self.floor[s] = lows

    def outcome(self, o):
        s = o["symbol"]
        i = self.idx[o["execution"]]
        dist = o["distance"]
        key = (s, i, dist)
        if key in self.cache:
            return self.cache[key]
        data = self.h.daily[s].data
        entry = float(data[i, 0]) * 1.0005
        stop = max(0.0, entry - dist)
        peak = -1e8
        factor = 1
        pending = ""
        locked = ""
        out = ""
        for j in range(i, len(data)):
            act = self.acts.get((s, j)) if j > i else None
            if act:
                factor *= act.multiplier
                stop = round(stop * act.multiplier, 10)
                if (act.bonus or act.transfer or act.rights) and act.listing:
                    locked = max(locked, act.listing.isoformat())
            if data[j, 4] <= 0:
                continue
            if pending and self.dates[j] >= locked:
                out = self.dates[j]
                break
            c = float(data[j, 3])
            peak = max(peak, 100 * (c / (entry * factor) - 1))
            if not pending:
                if c <= stop:
                    pending = "fixed_stop"
                elif c < self.floor[s][j]:
                    pending = "breakdown"
        self.cache[key] = out, peak, pending if out else ""
        return self.cache[key]

    def audit(self, orders, trades):
        actual = {(t["symbol"], t["entry"]): t for t in trades}
        for t in orders:
            s = t["symbol"]
            z = self.technical[s, t["signal"]]
            close(t["price"], z["price"])
            close(t["atr"], z["atr"])
            if t["filled"]:
                u = actual[s, t["execution"]]
                out, peak, why = self.outcome(t)
                assert (out, why) == (u["exit"], u["reason"]), (
                    s,
                    t["execution"],
                    out,
                    u["exit"],
                    why,
                    u["reason"],
                )
                close(peak, u["peak_pct"])

    def episodes(self, orders, bp, first_cash):
        events = []
        book = {}
        for t in sorted(orders, key=lambda x: (x["execution"], x["symbol"])):
            d = t["execution"]
            s = t["symbol"]
            state = t["state"]
            if not d or not (t["filled"] or state == "insufficient_cash"):
                continue
            r = book.get(s)
            if r and d < (r["exit"] or "9999"):
                if (
                    t["filled"]
                    and not r["later"]
                    and r["initial"] == "insufficient_cash"
                ):
                    r["later"] = d
                    r["later_weight"] = t["weight_pct"]
                if not t["filled"]:
                    r["rejects"] += 1
                continue
            if first_cash and state != "insufficient_cash":
                continue
            out, peak, why = self.outcome(t)
            r = dict(
                bp=bp,
                symbol=s,
                name=t["name"],
                signal=t["signal"],
                entry=d,
                initial=state,
                atr_pct=t["atr_pct"],
                target_pct=t["target_pct"],
                exit=out,
                reason=why,
                peak_pct=peak,
                rejects=int(not t["filled"]),
                later="",
                later_weight="",
            )
            book[s] = r
            events.append(r)
        return events
