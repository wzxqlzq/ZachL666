"""Frozen CN account simulator. Keep original risk, auction, cash and exit processing."""

import sys
import csv
import gzip
import json
from functools import lru_cache
from hashlib import sha256
from math import fsum
from pathlib import Path
from unittest.mock import patch
import numpy as np
from studies.manage import digest
from .common import guard, read, write, seal, load, dump, PIT_SHA, ROOT
from .panel import raw
from .cn_analysis import MODES
from .cn_actions import PIN8
from .cn_ledger import inputs, inspect, schedule, market, assemble
from .universe_review import LEDGER
from .transfer_ranks import VARIANTS

BOOKS = ("30A-26-VH", "22N-25-FR", "24A-25-FR")
POOLS = ("CSI", "F300")
MAIN = BOOKS[0]
RANKS = "6867c15d27cd99ff6cf30185016c0cb837aad4c52075529ca6b67bbbdf3f9778"
TAPES = "441617649c2ef745d1f80f1a93d23d1f9733bafb4f03cabde683f22e2c1acf8e"
RANKJOB = "050"
TAPEJOB = "051"
NEAR = {
    "trail11": {"trail": 0.11},
    "trail13": {"trail": 0.13},
    "risk08": {"risk": 0.008},
    "risk12": {"risk": 0.012},
    "break45": {"window": 45},
    "break65": {"window": 65},
    "atr15": {"length": 15},
    "atr25": {"length": 25},
    "stop175": {"stop": 1.75},
    "stop225": {"stop": 2.25},
}
EXTRA = {
    "cap27": {"caps": [0.27]},
    "cap24": {"caps": [0.24]},
    "center27": {"ceiling": 0.27},
    "budget0": {"budget": 0.0, "active": False},
    "budget8": {"budget": 0.08},
    "budget12": {"budget": 0.12},
}
FOCUS = (
    *BOOKS,
    "30A-26-FR",
    "30A-26-FH",
    "30A-26-VR",
    "28N-28-FR",
    "25N-30-FR",
    "26A-30-FR",
)


def params():
    from cnfreeze.ashare.replay import grid, policy, KEYS

    assert KEYS == BOOKS
    out = {}

    def add(k, tag, group, **extra):
        policy_dict = policy(k)
        policy_dict["gap"] = {"R": None, "L": 0.0, "H": 0.02}[k[-1]]
        meta = dict(
            strategy=k,
            group=group,
            variant=tag,
            ranking=extra.pop("ranking", "ref"),
            risk=extra.pop("risk", 0.01),
            window=extra.pop("window", 55),
            length=extra.pop("length", 20),
            stop=extra.pop("stop", 2.0),
        )
        policy_dict.update(extra)
        out[k + ("_" + tag if tag != "ref" else "")] = dict(**meta, policy=policy_dict)

    order = dict.fromkeys([*FOCUS, *grid().keys()])
    for k in order:
        if not k.startswith("18"):
            add(k, "ref", "grid")
    assert len(out) == 120
    for k in BOOKS:
        for tag, v in NEAR.items():
            add(k, tag, "local", **v)
        for tag in VARIANTS:
            if tag != "ref":
                add(k, tag, "rank", ranking=tag)
    for tag, v in EXTRA.items():
        add(MAIN, tag, "local", **v)
    return out


def form(days, live, rows, arms):
    nominations = {
        (x["universe"], x["week"]): frozenset(x["selected"].split(",")) for x in rows
    }
    assert len(nominations) == len(rows) == len(arms) * 498
    out = {}
    for a, (scope, tag) in arms.items():
        active = frozenset()
        size = VARIANTS[tag].slots
        pool = []
        for d, u in zip(days, live, strict=True):
            if (a, d) in nominations:
                active = nominations[(a, d)]
                assert len(active) == size
            if scope == "CSI":
                active &= u
            else:
                assert scope == "all"
            pool.append(active)
        out[a] = pool
    return out


def adjusted(v, s, i, window):
    raw = v.px[s]
    days = np.flatnonzero(raw[:i, 4])[-window:]
    assert len(days) == window
    prices = raw[days, 1:4].copy()
    for j, e in sorted(v.events.get(s, {}).items()):
        if days[0] < j <= i:
            for q in np.flatnonzero(days < j):
                prices[q] = [
                    round(float(x) * float(e["multiplier"]), 10) for x in prices[q]
                ]
    return prices.T


def levels(v, s, i, w, n, stop):
    hi, lo, c = adjusted(v, s, i, w)
    tr = np.maximum(hi[-n:], c[-n - 1 : -1]) - np.minimum(lo[-n:], c[-n - 1 : -1])
    atr = sum(map(float, tr)) / n
    # One-layer engine uses exactly 2N for quantity, heat and stop. Store half
    # the specified absolute stop distance as N. Market value uses separate ATR20.
    return float(hi.max()), float(lo[-20:].min()), atr * (stop / 2)


def verify_order(v, x, w, n, stop):
    s = x["symbol"]
    i, j = v.ix[x["signal"]], v.ix[x["day"]]
    a = v.px[s]
    h = []
    for t in range(i - 1, -1, -1):
        if a[t, 4] > 0:
            h.append(t)
            if len(h) == w:
                break
    assert len(h) == w
    ev = sorted(
        (k, float(e["multiplier"]))
        for k, e in v.events.get(s, {}).items()
        if h[-1] < k <= j
    )

    def at(t, c):
        z = float(a[t, c])
        for k, m in ev:
            if t < k <= i:
                z = round(z * m, 10)
        return z

    assert a[i, 3] > max(at(t, 1) for t in h) > 0
    if x["atr"] > 0:
        tr = [
            max(at(h[u], 1), at(h[u + 1], 3)) - min(at(h[u], 2), at(h[u + 1], 3))
            for u in reversed(range(n))
        ]
        dist = sum(tr) / n * stop
        for k, m in ev:
            if i < k <= j:
                dist *= m
        assert (
            abs(dist - 2 * x["atr"]) < 1e-8
            and abs(x["risk"] - dist * x["submitted"]) < 1e-5
        )
    return True


class Experiment:
    def __init__(self, root, storage, data):
        guard(root)
        self.root, self.storage = root, storage
        for k, h in [
            ("008", PIN8),
            ("036", LEDGER),
            (RANKJOB, RANKS),
            (TAPEJOB, TAPES),
        ]:
            assert seal(storage / k) == h, k
        assert (
            digest(data / "manifest.json") == PIT_SHA
            and storage.resolve() == ROOT.resolve()
        )
        src, plan, act = storage / "008", storage / RANKJOB, storage / TAPEJOB
        sys.path.insert(0, str(src))
        from cnfreeze.ashare import pool_replay as p

        self.p = p
        meta = load(act / "catalog.json")
        df, tape = raw(storage / "001")
        assert meta["days"] == df["days"] and meta["panels"] == RANKS
        idx = {s: i for i, s in enumerate(df["names"])}
        with np.load(act / "aux.npz") as z:
            aux = z["aux"]
        px = np.empty((*aux.shape[:2], 7), dtype=float)
        px[:, :, 4:] = aux
        del aux
        for j, s in enumerate(meta["extra"]):
            w = tape[:, idx[s]]
            for k, f in enumerate("ohlc"):
                px[j, :, k] = w[f] / 100
        del tape
        rows = read(plan / "choices.csv")
        arms = load(plan / "arms.json")
        v, cal, signal, prices, pools, live = inputs(
            src,
            storage / "reference",
            data,
            p,
            meta,
            quote_array=px,
            make_pools=lambda d, u: form(d, u, rows, arms),
        )
        self.v, self.cal, self.signal, self.prices, self.pools = (
            v,
            cal,
            signal,
            prices,
            pools,
        )
        self.days = v.days[120:]
        self.spec = params()
        assert self.spec[MAIN]["policy"] == load(src / "experiment.json")["policy"]
        self.gaps, self.watch = assemble(act, v, meta)
        self.terminal = schedule(v, data, meta, False)
        self.markets = {}
        self.act = act
        self.native = v.levels
        self.custom = lru_cache(220000)(
            lambda s, i, w, n, stop: levels(v, s, i, w, n, stop)
        )
        self.ready = {
            w: {s: np.cumsum(b[:, 4] > 0) > w for s, b in v.px.items()}
            for w in (45, 55, 65)
        }
        self.rows = []
        self.curves = {}
        self.hits = []
        self.claims = []
        self.regressions = 0
        dump(root / "spec.json", self.spec)
        dump(root / "sessions.json", self.days)
        self.events = {}
        for name in ["base", "delay"]:
            self.markets[name] = market(v, act, name, self.terminal, self.gaps)
            self.events[name] = v.events
        print("verified inputs", len(self.spec), len(meta["need"]), len(self.days))

    def replay(self, key, universe, mode, year=0, scenario="base"):
        p, v = self.p, self.v
        t = self.spec[key]
        w, n, stop = t["window"], t["length"], t["stop"]
        v.events = self.events[scenario]
        v.ready = self.ready[w]
        v.levels = (
            self.native
            if (w, n, stop) == (55, 20, 2.0)
            else lambda s, i: self.custom(s, i, w, n, stop)
        )
        pool = self.pools[universe + "_" + t["ranking"]]
        start = 0
        if year:
            start = next(i for i, d in enumerate(self.days) if d.startswith(str(year)))
            pool = [frozenset()] * (120 + start) + pool[120 + start :]
        tag = f"{scenario}_{year}_{universe}_{key}_{mode}"
        gaps = self.gaps

        class LocalBook(p.PoolBook):
            def settle(self, d, day):
                super().settle(d, day)
                for s, m in gaps.get(day, {}).items():
                    if s in self.buys:
                        sig, capital, atr = self.buys[s]
                        self.buys[s] = sig, capital, atr * m
                    if s in self.trades:
                        self.trades[s].update(m, 0, 0)
                        self.account.marks[s] = round(self.account.marks[s] * m, 10)
                        self.account.positions[s].stop *= m

        with patch.object(p.rules, "_board", p.pool_board):
            b = LocalBook(
                self.markets[scenario],
                v,
                t["policy"],
                pool,
                self.signal,
                self.prices,
                p.executions("CN")[mode],
                schedule=self.terminal,
                risk=t["risk"],
            ).run(self.cal)
        assert b.p["risks"] == [t["risk"]] and not b.frozen
        nav = np.array([p.INITIAL] + [r["nav"] for r in b.daily])
        assert np.all(nav[: start + 1] == p.INITIAL) and len(nav) == len(self.days) + 1
        check = p.audit(v, b.daily, b.orders, self.terminal)
        assert (
            check["days"] == len(self.days)
            and abs(fsum(t["net"] for t in b.done) - (nav[-1] - p.INITIAL)) < 1e-5
        )
        for x in b.orders:
            if x["side"] == "BUY":
                s = x["symbol"]
                assert all(
                    s in pool[i] for i in range(v.ix[x["signal"]], v.ix[x["day"]] + 1)
                )
                if w == 55:
                    p._breakout(v, pool, x)
                verify_order(v, x, w, n, stop)
        for s, sig, d in b.cancelled:
            assert s in pool[v.ix[sig]] and s not in pool[v.ix[d]]
        if key == MAIN and year == 0:
            old = f"{scenario}__L_{universe}__{mode}"
            with np.load(self.storage / "036/nav.npz") as z:
                assert np.array_equal(nav, z[old]), tag
            with gzip.open(
                self.storage / "036" / (old + "_orders.csv.gz"),
                "rt",
                encoding="utf-8-sig",
            ) as f:
                for a, x in zip(csv.DictReader(f), b.orders, strict=True):
                    assert a == {
                        k: "" if z is None else str(z) for k, z in x.items()
                    }, tag
            self.regressions += 1
        hits = inspect(v, b, self.gaps, self.watch)
        self.claims.extend(dict(tag=tag, **q) for q in b.conversions)
        self.hits.extend(dict(tag=tag, **x) for x in hits if x["watch"] or x["gap"])
        row = p.stats(key, mode, b)
        assert row["buys"] == len(b.done) and row["fills"] == check["fills"]
        fingerprint = sha256(
            json.dumps(b.orders, sort_keys=True, default=str).encode()
        ).hexdigest()
        row.update(
            tag=tag,
            pool=universe,
            variant=f"{scenario}_{year}_{universe}",
            scenario=scenario,
            year=year,
            order_sha=fingerprint,
            proxy=sum(x["proxy"] for x in hits),
            gaps=sum(x["gap"] for x in hits),
            watch=sum(x["watch"] for x in hits),
            conversions=len(b.conversions),
            **check,
        )
        if key in BOOKS and not year and scenario == "base":
            p.tape(self.root / (tag + "_orders.csv.gz"), b.orders)
        assert tag not in self.curves
        self.curves[tag] = nav
        self.rows.append(row)

    def finish(self):
        from cnfreeze.ashare.paired import validate_pairs

        for year in set(x["year"] for x in self.rows):
            for scenario in set(x["scenario"] for x in self.rows if x["year"] == year):
                rows = [
                    x
                    for x in self.rows
                    if x["year"] == year and x["scenario"] == scenario
                ]
                assert (
                    len(validate_pairs(rows, keys=set(x["strategy"] for x in rows)))
                    == 2
                )
        write(self.root / "accounts.csv", self.rows)
        dump(self.root / "events.json", self.hits)
        dump(self.root / "terminal.json", self.claims)
        np.savez_compressed(self.root / "curves.npz", **self.curves)
        print(
            "final",
            len(self.rows),
            self.regressions,
            sum(x["attempts"] for x in self.rows),
            max(x["max_error"] for x in self.rows),
            len(self.hits),
            sum(x["conversions"] for x in self.rows),
        )


def run(root, storage, data, group):
    e = Experiment(root, storage, data)
    if group == "grid":
        keys = [k for k, r in e.spec.items() if r["group"] == "grid"]
    elif group == "local":
        keys = [*BOOKS, *[k for k, r in e.spec.items() if r["group"] != "grid"]]
    elif group == "delay":
        keys = list(BOOKS)
    else:
        raise ValueError(group)
    for j, k in enumerate(keys):
        for a in POOLS:
            for m in MODES:
                e.replay(k, a, m, scenario="delay" if group == "delay" else "base")
        print("done", j + 1, len(keys), k, len(e.rows), sum(q["gaps"] for q in e.rows))
    e.finish()


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:4]), sys.argv[4])
