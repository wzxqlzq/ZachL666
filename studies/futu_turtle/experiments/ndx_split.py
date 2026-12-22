"""Strict date split. No validation panel or statistics are loaded by train()."""

import argparse, csv, gzip, json, shutil, itertools, statistics, math, sys
from pathlib import Path
from datetime import date
from types import SimpleNamespace as NS
from collections import defaultdict
from studies.manage import verify
from vnpy_research.config import parse_config
from vnpy_research.data import prepare
from vnpy_research.markets import MARKETS
from .market import rows, save, BASE
from .ndx_v9 import Book, ROOT, START, sha, stats

AXES = dict(
    mom=[20, 60, 120],
    entry=[20, 55],
    exit=[10, 20],
    risk=[0.005, 0.0075, 0.01],
    max_layers=[1, 4],
    cap=[1.0, 2.0],
)
GRID = list(itertools.product(*AXES.values()))
ORIGINAL = (20, 20, 10, 0.01, 4, 2.0)
FIRST = date(2010, 1, 1)
CUT = date(2020, 1, 1)
PIT = date(2017, 1, 1)
END = date(2026, 12, 16)
FREEZE = "08cfb8fc077ea40bf175d7b725fd44ebfa4102742ecf6b88fb3645ca12225473"


def settings(x, slip=5):
    return dict(zip(AXES, x)) | dict(top=4, slip=slip)


def load(root, old, training):
    start = "2017-01-03" if training else "2019-01-02"
    end = "2019-12-31" if training else str(END)
    raw = dict(
        name="split_v9",
        interval="1d",
        start=start,
        end=end,
        benchmarks=True,
        markets=dict(
            US=dict(
                initial_cash=START,
                currency="USD",
                universe_csv="US_membership.csv",
                terminal_policy="strict",
            )
        ),
    )
    cfg = parse_config(raw, base=root)
    p = cfg.markets[0]
    h = prepare(cfg, p, root, download=False)
    assert (
        h.pit
        and h.index_name == "NDX"
        and not any(x["status"] == "BLOCKED" for x in h.quality)
    )
    if not training:
        h.sessions = {d: v for d, v in h.sessions.items() if d >= CUT}
        return h, {d: set(p.eligible(d)) for d in h.sessions}
    assert sha(old / "frozen_sha256.json") == FREEZE
    for name, digest in json.loads((old / "frozen_sha256.json").read_text()).items():
        assert sha(old / "frozen" / name) == digest
    snaps = {
        date.fromisoformat(k): {s + ".NASDAQ" for s in v}
        for k, v in json.loads((old / "frozen/pre_membership.json").read_text()).items()
    }
    assert snaps[max(snaps)] == set(p.eligible(min(h.sessions)))
    us = MARKETS["US"]
    h.sessions = {
        **{d: None for d in us.sessions(FIRST, date(2016, 12, 31))},
        **h.sessions,
    }
    pools = {
        d: set(p.eligible(d)) if d >= PIT else snaps[max(e for e in snaps if e <= d)]
        for d in h.sessions
    }
    data = {
        s: {d: r for d, r in ds.rows.items() if d >= PIT} for s, ds in h.daily.items()
    }
    known = set(data)
    h.actions = {d: v for d, v in h.actions.items() if d >= PIT}
    with gzip.open(old / "frozen/bars.csv.gz", "rt") as stream:
        reader = csv.reader(stream)
        next(reader)
        for k, day, *values in reader:
            d = date.fromisoformat(day)
            v = tuple(map(float, values))
            if k == "^NDX":
                if d in h.sessions:
                    h.index[d] = NS(open=v[0], close=v[3])
                continue
            s = k + ".NASDAQ"
            if d >= PIT and s in known:
                continue
            series = data.setdefault(s, {})
            if v[5]:
                prev = series[next(reversed(series))][3]
                assert 0 < v[5] < prev
                h.actions.setdefault(d, []).append(
                    NS(symbol=s, cash=v[5], multiplier=1 - v[5] / prev)
                )
            series[d] = v[:5]
    h.daily = {s: NS(rows=z) for s, z in data.items()}
    # On a discontinued supplementary line, realise the final mark only on the
    # following session. All such conversions are reported, never backdated.
    for s, z in data.items():
        if s in known or not z:
            continue
        last = max(z)
        nxt = min(d for d in h.sessions if d > last)
        h.terminals.setdefault(nxt, set()).add(s)
        h.settlements.setdefault(nxt, {})[s] = (z[last][3], "supplement_last_mark")
    assert set(h.sessions) == set(h.index) and max(h.sessions) < CUT
    return h, pools


def features(h, pools, params):
    days = sorted(set(h.sessions).union(*(v.rows.keys() for v in h.daily.values())))
    past = defaultdict(list)
    ema = {}
    ended = set()
    moments = sorted({x["mom"] for x in params})
    entries = sorted({x["entry"] for x in params})
    for d in days:
        ended.update(h.terminals.get(d, ()))
        for a in h.actions.get(d, ()):
            s = a.symbol
            if past[s]:
                past[s] = [tuple(v * a.multiplier for v in bar) for bar in past[s]]
                ema[s] *= a.multiplier
        if d in h.sessions:
            pool = pools[d] - ended
            fx = {n: {} for n in entries}
            rank = {n: {} for n in moments}
            for s, seq in past.items():
                if s in ended or len(seq) < 89:
                    continue
                atr = round(
                    sum(
                        max(a[2], b[0]) - min(a[2], b[1])
                        for a, b in zip(seq[-15:], seq[-14:])
                    )
                    / 14,
                    8,
                )
                if atr <= 0:
                    continue
                lo = {n: min(x[1] for x in seq[-n:]) for n in (10, 20)}
                for n in entries:
                    fx[n][s] = NS(
                        atr=atr, ema=ema[s], lo=lo, hi=max(x[0] for x in seq[-n:])
                    )
                if s in pool:
                    for n in moments:
                        if len(seq) > n:
                            rank[n][s] = seq[-1][2] / seq[-n - 1][2] - 1
            ranks = {n: sorted(r, key=lambda s: (-r[s], s)) for n, r in rank.items()}
            assert all(len(r) >= 4 for r in ranks.values())
            yield d, pool, ranks, fx
        for s, ds in h.daily.items():
            bar = ds.rows.get(d)
            if not bar:
                continue
            seq = past[s]
            seq.append(bar[1:4])
            if len(seq) > 121:
                seq.pop(0)
            c = bar[3]
            ema[s] = c if s not in ema else ema[s] + (c - ema[s]) / 45


class Strategy(Book):
    def queue(self, s, d, why, *args, **kwargs):
        if why == "add" and self.cfg.max_layers == 1:
            return
        super().queue(s, d, why, *args, **kwargs)


def metric(nav, start=START):
    return stats(nav, nav, start)


def grid(h, pools):
    rules = [settings(x) for x in GRID]
    books = [Strategy(f"p{i:03}", rule) for i, rule in enumerate(rules)]
    for b in books:
        b.nav = []
        b.closed = [0, 0]
        b.proxies = 0
    for i, (d, pool, ranks, fx) in enumerate(features(h, pools, rules)):
        for b in books:
            b.step(d, pool, ranks[b.cfg.mom], fx[b.cfg.entry], h)
            b.nav.append(b.curve[-1]["equity"])
            b.closed[int(d.year >= 2015)] += len(b.trades)
            b.proxies += sum(
                x["reason"] == "settle_supplement_last_mark" for x in b.income
            )
            b.orders.clear()
            b.curve.clear()
            b.income.clear()
            b.trades.clear()
        if i % 500 == 0:
            print("training", i, d, flush=True)
    mid = sum(d.year < 2015 for d in h.sessions)
    values = {}
    for x, b in zip(GRID, books):
        a = metric(b.nav[:mid])
        z = metric(b.nav[mid:], b.nav[mid - 1])
        total = metric(b.nav)
        base = 0.5 * (total["sharpe"] + min(a["sharpe"], z["sharpe"]))
        values[x] = dict(
            code=b.key,
            **settings(x),
            **total,
            first=a["total"],
            second=z["total"],
            sharpe1=a["sharpe"],
            sharpe2=z["sharpe"],
            closed1=b.closed[0],
            closed2=b.closed[1],
            proxy_events=b.proxies,
            eligible=min(a["total"], z["total"]) > 0 and min(b.closed) >= 30,
            raw_score=base,
        )
    for x, t in values.items():
        nb = []
        for j, levels in enumerate(AXES.values()):
            for step in (-1, 1):
                nxt = levels.index(x[j]) + step
                if 0 <= nxt < len(levels):
                    v = x[:j] + (levels[nxt],) + x[j + 1 :]
                    nb.append(values[v]["raw_score"])
        t.update(
            neighbors=len(nb),
            neighbor_score=statistics.median(nb),
            score=0.5 * (t["raw_score"] + statistics.median(nb)),
        )
    ranked = sorted(
        values,
        key=lambda x: (
            not values[x]["eligible"],
            -values[x]["score"],
            -values[x]["mdd"],
            values[x]["code"],
        ),
    )
    return [values[x] for x in ranked], settings(ranked[0])


def detailed(out, h, pools, scenarios):
    books = [Strategy(k, v) for k, v in scenarios.items()]
    ranksave = []
    for d, pool, ranks, fx in features(h, pools, scenarios.values()):
        for n, r in ranks.items():
            ranksave.append(
                dict(
                    date=d,
                    mom=n,
                    members=len(pools[d]),
                    rankable=len(r),
                    first=r[0],
                    second=r[1],
                    third=r[2],
                    fourth=r[3],
                )
            )
        for b in books:
            b.step(d, pool, ranks[b.cfg.mom], fx[b.cfg.entry], h)
    rows(out / "ranks.csv", ranksave)
    days = sorted(h.sessions)
    ndx = [START * h.index[d].close / h.index[days[0]].open for d in days]
    rows(out / "ndx.csv", [dict(date=d, equity=v) for d, v in zip(days, ndx)])
    summary = []
    annual = []
    for b in [*books, None]:
        k = b.key if b else "ndx"
        nav = [x["equity"] for x in b.curve] if b else ndx
        if b:
            info = b.output(out)
            info["proxy_events"] = sum(
                x["reason"] == "settle_supplement_last_mark" for x in b.income
            )
            info["over200"] = sum(x["gross"] > 2 for x in b.curve)
        else:
            info = dict.fromkeys(info, "")
        rolling = [y / x - 1 for x, y in zip(nav, nav[756:])]
        idx = [y / x - 1 for x, y in zip(ndx, ndx[756:])]
        summary.append(
            dict(
                strategy=k,
                **metric(nav),
                **info,
                windows=len(rolling),
                profitable=sum(x > 0 for x in rolling),
                beat=sum(x > y for x, y in zip(rolling, idx)),
                worst=min(rolling),
                best=max(rolling),
            )
        )
        for y in sorted({d.year for d in days}):
            indices = [i for i, d in enumerate(days) if d.year == y]
            wins = [nav[i] for i in indices]
            annual.append(
                dict(
                    strategy=k,
                    year=y,
                    days=len(indices),
                    **metric(wins, nav[indices[0] - 1] if indices[0] else START),
                )
            )
    rows(out / "summary.csv", summary)
    rows(out / "annual.csv", annual)
    rows(out / "quality.csv", h.quality)
    print([(x["strategy"], round(x["annual"], 5), round(x["mdd"], 5)) for x in summary])
    return summary


def main():
    p = argparse.ArgumentParser()
    for k in ["data-dir", "output-dir", "early-dir", "lock"]:
        p.add_argument("--" + k, type=Path)
    p.add_argument("--lock-sha")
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
    train = args.lock is None
    shutil.copytree(BASE, out / "code")
    save(
        out / "sources.json",
        {
            str(f.relative_to(out / "code")): sha(f)
            for f in (out / "code").rglob("*")
            if f.is_file()
        },
    )
    files = {
        k: sha(BASE / "experiments" / k)
        for k in ("ndx_split.py", "ndx_v9.py", "fees.py", "margin.py", "engine.py")
    }
    manifest = sha(root / "manifest.json")
    if not train:
        assert args.lock_sha and sha(args.lock) == args.lock_sha
        lock = json.loads(args.lock.read_text())
        assert (
            lock["source"] == files
            and lock["release"] == manifest
            and lock["end"] == "2019-12-31"
        )
        shutil.copyfile(args.lock, out / "locked.json")
    h, pools = load(root, args.early_dir, train)
    days = sorted(h.sessions)
    assert max(days) < CUT if train else min(days) >= CUT
    print("dates", min(days), max(days), len(days), flush=True)
    if train:
        scores, rule = grid(h, pools)
        rows(out / "training_grid.csv", scores)
        assert len(scores) == 144
        print("best", scores[0], flush=True)
        save(
            out / "locked.json",
            dict(
                source=files,
                release=manifest,
                supplement=FREEZE,
                start=min(days),
                end=max(days),
                rule=rule,
                selection=scores[0],
                qualified=sum(x["eligible"] for x in scores),
                grid=sha(out / "training_grid.csv"),
            ),
        )
        print("LOCK SHA256", sha(out / "locked.json"), flush=True)
    else:
        rule = lock["rule"]
    scenarios = dict(selected=rule, original=settings(ORIGINAL))
    if not train:
        scenarios["stress"] = dict(rule, slip=10)
    save(
        out / "parameters.json",
        dict(
            args=sys.argv,
            scenarios=scenarios,
            days=len(days),
            start=days[0],
            end=days[-1],
            train=train,
            axes=AXES,
        ),
    )
    summary = detailed(out, h, pools, scenarios)
    if train:
        for k in ["end", "mdd", "sharpe"]:
            assert math.isclose(scores[0][k], summary[0][k])


if __name__ == "__main__":
    main()
