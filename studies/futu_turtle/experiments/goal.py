"""Frozen train-first search. Phase two tests a fixed order only until the first success."""

import argparse, ctypes as ct, os, csv, gzip, shutil, json, itertools, sys, subprocess
from collections import defaultdict, Counter
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd
from studies.manage import verify
from .ndx_split import load, ROOT, BASE, sha, save, rows

RANK = [
    "mom60",
    "mom120",
    "mom250",
    "skip120",
    "mix",
    "risk60",
    "risk120",
    "risk250",
    "steady",
    "quiet",
    "slope",
    "drop",
]
SIGNAL = [
    "break20",
    "break55",
    "break120",
    "break250",
    "dip3",
    "dip10",
    "dip20",
    "reclaim",
    "near",
    "pull",
    "trend",
    "wash",
]
EXIT = [
    "low10",
    "low20",
    "low40",
    "low60",
    "low100",
    "ma50",
    "ma100",
    "ma200",
    "trail3",
    "trail5",
    "trail8",
    "bounce5",
    "bounce10",
    "bounce20",
    "high10",
]


def matrix(h, pools):
    days = sorted(h.sessions)
    syms = sorted(h.daily)
    ds = {d: i for i, d in enumerate(days)}
    D, S = len(days), len(syms)
    tape = np.zeros((D, S, 21), dtype="d")
    tape[:, :, 6] = -1
    ranks = np.full((len(RANK), D, S), -np.inf, dtype="f")
    signals = np.zeros((len(SIGNAL), D, S), dtype=bool)
    actions = defaultdict(dict)
    for d, aa in h.actions.items():
        for a in aa:
            actions[a.symbol][d] = a
    breadth = np.zeros(D)
    cnt = np.zeros(D)
    for j, s in enumerate(syms):
        active = np.array([s in pools[d] for d in days])
        b = tape[:, j, :]
        b[:, 7] = active
        for d, ss in h.terminals.items():
            if d in ds and s in ss:
                b[ds[d] :, 5] = 1
                b[ds[d] :, 7] = 0
        for d, pays in h.settlements.items():
            if d in ds and s in pays:
                val, kind = pays[s]
                assert val is not None
                b[ds[d], 6] = val
                if "supplement" in kind:
                    b[ds[d], 7] = 2
        for d, a in actions[s].items():
            if d in ds:
                b[ds[d], 4] = a.cash
        # YHOO left before the post-delisting payments. Disallow an unmodelled held claim.
        data = h.daily[s].rows
        seq = sorted(data)
        if len(seq) < 89:
            continue
        cur = 1.0
        fac = []
        timeline = sorted(actions[s].items())
        k = 0
        for d in seq:
            while k < len(timeline) and timeline[k][0] <= d:
                cur *= timeline[k][1].multiplier
                k += 1
            fac.append(cur)
        adj = pd.Series(fac)
        obs = np.array([data[d][:4] for d in seq])
        O, H, L, C = (pd.Series(x) / adj for x in obs.T)
        prev = C.shift()
        tr = pd.Series(np.maximum(H, prev) - np.minimum(L, prev))
        atr = tr.rolling(14).mean()
        accept = [(ds[d], i) for i, d in enumerate(seq) if d in ds]
        if not accept:
            continue
        idx, q = np.array(accept).T
        b[idx, :4] = obs[q]
        b[idx, 8] = np.round((atr * adj).to_numpy()[q], 8)
        for n, v in enumerate((10, 20, 40, 60, 100)):
            b[idx, 9 + n] = (L.shift().rolling(v).min() * adj).to_numpy()[q]
        for n, v in enumerate((50, 100, 200, 5, 10, 20)):
            b[idx, 14 + n] = (C.rolling(v).mean() * adj).to_numpy()[q]
        b[idx, 20] = (H.shift().rolling(10).max() * adj).to_numpy()[q]
        ema = C.ewm(span=89, adjust=False).mean()
        trend = C > ema
        above = C > C.rolling(50).mean()
        ok = active[idx] & (b[idx, 5] == 0) & (q >= 88) & (b[idx, 8] > 0)
        breadth[idx] += ok & above.to_numpy()[q]
        cnt[idx] += ok
        ma = C.rolling(10).mean()
        ret = C.pct_change()
        vol = ret.rolling(60).std()
        mom = lambda n: C / C.shift(n) - 1
        m20, m60, m120, m250 = map(mom, (20, 60, 120, 250))
        scores = [
            m60,
            m120,
            m250,
            C.shift(10) / C.shift(120) - 1,
            0.5 * m60 + 0.3 * m120 + 0.2 * m250,
            m60 / vol,
            m120 / ret.rolling(120).std(),
            m250 / ret.rolling(250).std(),
            (ret > 0).rolling(120).mean() + 0.1 * m120,
            -vol,
            (C.rolling(20).mean() / C.rolling(120).mean() - 1) / vol,
            -mom(4) / vol,
        ]
        for ix, z in enumerate(scores):
            arr = z.to_numpy()[q]
            ranks[ix, idx, j] = np.where(ok & np.isfinite(arr), arr, -np.inf)

        def hh(n):
            return H.shift().rolling(n).max()

        def ll(n):
            return L.shift().rolling(n).min()

        conditions = [trend & (C > hh(n)) for n in (20, 55, 120, 250)]
        conditions.extend(
            [
                trend & (C < ll(3)),
                trend & (L < ll(10)),
                (m120 > 0) & (L < ll(20)),
                trend & (C > ma) & (prev <= ma.shift()),
                trend & (C > hh(55) - 1.5 * atr) & (C < prev),
                trend & (mom(3) < -atr / C),
                trend & (C > ma),
                (C < ll(5)) & (C < C.rolling(10).mean() - atr),
            ]
        )
        for ix, z in enumerate(conditions):
            signals[ix, idx, j] = ok & z.to_numpy()[q]
    ind = sorted(h.index)
    index = pd.Series({d: h.index[d].close for d in ind})
    if ind[0].year == 2010:
        old = ROOT / "results/futu_turtle/010/frozen/bars.csv.gz"
        with gzip.open(old, "rt") as f:
            start = {
                date.fromisoformat(x["date"]): float(x["c"])
                for x in csv.DictReader(f)
                if x["symbol"] == "^NDX" and x["date"] < "2010"
            }
        index = pd.concat([pd.Series(start), index])

    def bull(n):
        return (index > index.rolling(n).mean()).loc[days].to_numpy()

    good = bull(200)
    markets = dict(
        none=np.ones(D),
        ma200=good,
        ma50=bull(50),
        wide=breadth / np.maximum(1, cnt) > 0.5,
        flat200=np.where(good, 1, -1),
        weak=breadth / np.maximum(1, cnt) < 0.5,
        slow=(index.rolling(50).mean() > index.rolling(200).mean())
        .loc[days]
        .to_numpy(),
    )
    rates = np.array(
        [
            0.0000278
            if str(d) < "2025-05-14"
            else (0.0 if str(d) < "2026-04-04" else 0.0000206)
            for d in days
        ],
        dtype="d",
    )
    orders = [np.argsort(-r, axis=1, kind="stable") for r in ranks]
    return dict(
        days=days,
        syms=syms,
        tape=tape,
        ranks=ranks,
        signals=signals,
        orders=orders,
        rates=rates,
        markets={k: np.array(v, dtype="i") for k, v in markets.items()},
        mid=sum(d.year < (2015 if days[0].year == 2010 else 2023) for d in days),
        ndx=np.array([60000 * h.index[d].close / h.index[days[0]].open for d in days]),
    )


def choices(m, rank, signal, top):
    k = RANK.index(rank)
    order = m["orders"][k][:, :top]
    valid = m["signals"][SIGNAL.index(signal)] & np.isfinite(m["ranks"][k])
    i, j = np.nonzero(np.take_along_axis(valid, order, axis=1))
    out = np.full((len(order), 8), -1, dtype="i")
    if i.size:
        col = np.arange(i.size) - np.maximum.accumulate(
            np.where(np.r_[True, i[1:] != i[:-1]], np.arange(i.size), 0)
        )
        keep = col < 8
        out[i[keep], col[keep]] = order[i[keep], j[keep]]
    return out


class Sim:
    def __init__(self, out, m):
        self.m = m
        lib = out / "goal.so"
        subprocess.run(
            [
                "gcc",
                "-std=c11",
                "-O3",
                "-fPIC",
                "-shared",
                str(BASE / "experiments/goal.c"),
                "-lm",
                "-o",
                str(lib),
            ],
            check=True,
            env=dict(os.environ, TMPDIR=str(out)),
        )
        self.fun = ct.CDLL(str(lib)).simulate
        self.fun.argtypes = (
            [ct.c_int] * 4
            + [ct.c_void_p] * 4
            + [ct.c_int]
            + [ct.c_double] * 3
            + [ct.c_int, ct.c_void_p, ct.c_void_p]
        )
        self.fun.restype = None
        D, S, F = m["tape"].shape
        self.nav = np.empty(D)
        self.res = np.empty(13)
        self.fixed = (D, S, F, m["mid"], m["tape"].ctypes.data, m["rates"].ctypes.data)
        self.key = None

    def run(self, cfg, slip=5, delay=0):
        rank, signal, top, reg, ex, stop, risk = cfg
        key = (rank, signal, top)
        if self.key != key:
            self.buy = choices(self.m, *key)
            self.key = key
        self.fun(
            *self.fixed,
            self.buy.ctypes.data,
            self.m["markets"][reg].ctypes.data,
            EXIT.index(ex),
            stop,
            risk,
            slip / 10000,
            delay,
            self.nav.ctypes.data,
            self.res.ctypes.data,
        )
        return self.res


def configs():
    for rank, signal, top in itertools.product(RANK, SIGNAL, [4, 15, 1000]):
        # When all signals qualify, the orders still follow the rank.
        bounce = signal in ("dip3", "dip10", "dip20", "wash", "pull")
        markets = (
            ["none", "ma200", "ma50", "wide", "flat200", "weak", "slow"]
            if bounce
            else ["none", "ma200", "ma50", "wide", "flat200", "slow"]
        )
        exits = (
            [
                "low20",
                "low60",
                "ma100",
                "trail5",
                "bounce5",
                "bounce10",
                "bounce20",
                "high10",
            ]
            if bounce
            else [
                "low10",
                "low20",
                "low40",
                "low60",
                "low100",
                "ma50",
                "ma100",
                "ma200",
                "trail3",
                "trail5",
                "trail8",
            ]
        )
        for market, ex, (stop, risk) in itertools.product(
            markets, exits, [(2.0, 0.0075), (4.0, 0.01), (4.0, -0.24)]
        ):
            yield (rank, signal, top, market, ex, stop, risk)


def baseinfo():
    return {
        f.name: sha(f)
        for f in [
            BASE / "experiments" / n
            for n in [
                "goal.c",
                "goal.py",
                "ndx_split.py",
                "ndx_v9.py",
                "fees.py",
                "engine.py",
            ]
        ]
    }


KEYS = ["rank", "signal", "top", "market", "exit", "stop", "risk"]
RESULTS = "sharpe mdd annual sharpe1 mdd1 annual1 sharpe2 mdd2 annual2 closed first_closed proxies exposure".split()


def train(sim, out):
    hits = []
    count = 0
    passed = 0
    mx = -100
    with gzip.open(out / "grid.csv.gz", "xt", compresslevel=1) as f:
        wr = csv.writer(f)
        wr.writerow(["id"] + KEYS + RESULTS)
        for i, cfg in enumerate(configs(), 1):
            r = sim.run(cfg)
            assert np.isfinite(r).all()
            wr.writerow([i, *cfg, *np.round(r, 9)])
            mx = max(mx, r[0])
            if r[0] > 1 and r[1] >= -0.3:
                passed += 1
                if min(r[5], r[8]) > 0 and min(r[10], r[9] - r[10]) >= 20 and not r[11]:
                    score = (r[0] + min(r[3], r[6])) / 2
                    hits.append(
                        dict(
                            id=i,
                            cfg=cfg,
                            score=score,
                            metrics=dict(zip(RESULTS, r.tolist())),
                        )
                    )
            if i % 10000 == 0:
                print(i, "eligible", len(hits), "peak", mx, flush=True)
            count = i
    hits.sort(key=lambda t: -t["score"])
    order = Counter()
    for x in hits:
        family = tuple(x["cfg"][:2])
        x["round"] = order[family]
        order[family] += 1
    hits.sort(key=lambda t: t["round"])
    save(
        out / "lock.json",
        dict(
            source=baseinfo(),
            tried=count,
            passed=passed,
            eligible=len(hits),
            max_sharpe=mx,
            grid=sha(out / "grid.csv.gz"),
            queue=hits,
        ),
    )
    print(
        "training",
        count,
        passed,
        len(hits),
        "peak",
        mx,
        "sha",
        sha(out / "lock.json"),
        flush=True,
    )
    if hits:
        print(hits[0])


def test(sim, out, lock):
    log = []
    for t in lock["queue"]:
        cfg = t["cfg"]
        r = sim.run(cfg)
        log.append(
            dict(id=t["id"], **dict(zip(KEYS, cfg)), **dict(zip(RESULTS, r.tolist())))
        )
        if r[0] > 1 and r[1] >= -0.3:
            save(
                out / "winner.json", dict(train=t, validation=log[-1], attempt=len(log))
            )
            print("pass", len(log), t, log[-1], flush=True)
            break
    rows(out / "tested.csv", log)
    print(
        "examined",
        len(log),
        "max sharpe",
        max((x["sharpe"] for x in log), default=None),
    )


def main():
    p = argparse.ArgumentParser()
    for k in ("data-dir", "output-dir", "early-dir", "lock"):
        p.add_argument("--" + k, type=Path)
    p.add_argument("--digest")
    args = p.parse_args()
    out = args.output_dir.resolve()
    root = args.data_dir.resolve()
    assert (
        out.parent == ROOT / "results/futu_turtle"
        and root == ROOT / "research_data/pit_cn_us_20261216"
    )
    assert json.loads((out / "run.json").read_text())["references"] == verify(
        "futu_turtle"
    )
    train_phase = args.lock is None
    if not train_phase:
        assert sha(args.lock) == args.digest
        lock = json.loads(args.lock.read_text())
        assert lock["source"] == baseinfo()
    shutil.copytree(BASE, out / "code")
    save(
        out / "params.json",
        dict(
            args=sys.argv,
            source=baseinfo(),
            pit=sha(root / "manifest.json"),
            early=sha(args.early_dir / "frozen_sha256.json"),
        ),
    )
    h, pools = load(root, args.early_dir, train_phase)
    m = matrix(h, pools)
    print(m["days"][0], m["days"][-1], m["tape"].shape, flush=True)
    del h, pools
    sim = Sim(out, m)
    if train_phase:
        train(sim, out)
    else:
        test(sim, out, lock)


if __name__ == "__main__":
    main()
