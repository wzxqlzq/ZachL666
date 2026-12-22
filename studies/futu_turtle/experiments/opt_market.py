"""Feature panels for out-of-basket comparisons; only completed prices in signals."""

import hashlib, math, shutil
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace as NS
import polars as pl
from .market import SYMS, NY, SP, RULE, load, validate_feed, rows, save

AUX = [
    "AMZN.NASDAQ",
    "CAT.NYSE",
    "COST.NASDAQ",
    "GOOGL.NASDAQ",
    "JNJ.NYSE",
    "JPM.NYSE",
    "KO.NYSE",
    "MSFT.NASDAQ",
    "PG.NYSE",
    "XOM.NYSE",
]
EXTRA = ["US." + s.split(".")[0] for s in AUX]
COMMON = date(2026, 12, 16)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def prepare(ref, public, out):
    data = load(ref, out)
    save(out / "feed.json", validate_feed(data, ref, out))
    stamps = {}
    quality = []
    missing = []
    common = {d: a for d, a in data.sessions.items() if d <= COMMON}
    warm = list(RULE.sessions(date(2024, 5, 1), date(2024, 12, 31)))[-120:]
    for s, target in zip(AUX, EXTRA):
        data.div[target] = {}
        for tf in ["1d", "1h"]:
            raw = {}
            for year in range(2023 if tf == "1d" else 2025, 2027):
                rel = Path(s) / tf / (str(year) + ".parquet")
                p = public / rel
                dest = out / "cache" / rel
                dest.parent.mkdir(exist_ok=True, parents=True)
                h = sha(p)
                shutil.copyfile(p, dest)
                assert sha(dest) == h == sha(p)
                stamps[str(rel)] = h
                for ts, o, hi, lo, c, v, div, split in (
                    pl.read_parquet(dest)
                    .select(
                        "stamp",
                        "open",
                        "high",
                        "low",
                        "close",
                        "volume",
                        "dividend",
                        "split",
                    )
                    .iter_rows()
                ):
                    when = datetime.fromtimestamp(ts, NY)
                    key = when.date() if tf == "1d" else when
                    if when.date() > COMMON:
                        continue
                    if tf == "1d":
                        if when.date() >= date(2025, 1, 1):
                            assert split in (None, 0, 1)
                        if div and math.isfinite(div) and div > 0:
                            data.div[target][key] = div
                    if (
                        not all(
                            x and x > 0 and math.isfinite(x) for x in [o, hi, lo, c, v]
                        )
                        or not lo <= min(o, c) <= max(o, c) <= hi
                    ):
                        continue
                    assert key not in raw
                    raw[key] = NS(
                        o=round(o, 4), h=round(hi, 4), l=round(lo, 4), c=round(c, 4)
                    )
            required = (
                list(common)
                if tf == "1d"
                else [k.start for a in common.values() for k in a]
            )
            miss = [x for x in required if x not in raw]
            rate = 1 - len(miss) / len(required)
            missing.extend(dict(symbol=target, tf=tf, ts=x) for x in miss)
            quality.append(
                dict(
                    symbol=target,
                    tf=tf,
                    expected=len(required),
                    missing=len(miss),
                    coverage=rate,
                )
            )
            if tf == "1d":
                assert not miss and all(x in raw for x in warm), (s, miss[:5])
                data.daily[target] = raw
            else:
                assert rate >= 0.95 and all(
                    any(k.start in raw for k in a) for a in common.values()
                )
                data.hours[target] = raw
    save(out / "external_sha256.json", stamps)
    rows(out / "external_quality.csv", quality)
    rows(out / "external_gaps.csv", missing)
    # Supervised inputs use yesterday and older closes only. Apply known ex-date factor to history.
    ff = {}
    for s in SYMS + EXTRA + [SP]:
        series = []
        ema = None
        for d, b in sorted(data.daily[s].items()):
            dividend = data.div.get(s, {}).get(d, 0.0)
            if dividend and series:
                factor = 1 - dividend / series[-1].c
                for x in series:
                    x.h *= factor
                    x.l *= factor
                    x.c *= factor
                ema *= factor
            if d in data.sessions:
                h = series[-1].c
                f = NS(
                    hi={n: max(x.h for x in series[-n:]) for n in (10, 20, 40, 55)},
                    lo={n: min(x.l for x in series[-n:]) for n in (5, 10, 20)},
                    ema=ema,
                    atr=round(
                        sum(
                            max(a.c, b2.h) - min(a.c, b2.l)
                            for a, b2 in zip(series[-15:], series[-14:])
                        )
                        / 14,
                        8,
                    ),
                    momentum={
                        n: h / series[-n - 1].c - 1 for n in (15, 20, 25, 30, 60, 120)
                    },
                    regime=h > sum(x.c for x in series[-200:]) / 200,
                    slope=h > sum(x.c for x in series[-50:]) / 50 and h > series[-51].c,
                )
                if s in SYMS:
                    old = data.features[d, s]
                    assert (
                        f.hi[20] == max(old.high)
                        and f.lo[10] == min(old.low[:10])
                        and f.atr == old.atr
                        and f.ema == old.ema
                    )
                ff[d, s] = f
            series.append(NS(h=b.h, l=b.l, c=b.c))
            ema = b.c if ema is None else ema + (b.c - ema) / 45
    data.ff = ff
    return data


def tape(data, syms, until, delay=False, lag_day=False):
    # Precompute quotes and decision references, never use an execution bar's close as signal.
    days = []
    marks = {s: 0.0 for s in syms}
    prev = None
    for d, slots in data.sessions.items():
        if d > until:
            break
        bars = []
        for j, t in enumerate(slots):
            last = j == len(slots) - 1
            ref = slots[j - (2 if delay and j >= 2 else 1)].start if j else None
            signal = []
            op = []
            cl = []
            for i, s in enumerate(syms):
                bar = data.hours[s].get(t.start)
                prior = data.hours[s].get(ref)
                op.append(bar.o if bar else marks[s])
                if prior and bar:
                    assert ref < t.start and ref.date() == d
                    signal.append((i, prior))
                marks[s] = data.daily[s][d].c if last else (bar.c if bar else marks[s])
                cl.append(marks[s])
            bars.append((j, t.start, t.end, ref, op, cl, signal))
        f = [data.ff[d, s] for s in syms]
        if lag_day and prev:
            f = [
                NS(
                    **(
                        vars(cur)
                        | dict(
                            hi=data.ff[prev, s].hi,
                            lo=data.ff[prev, s].lo,
                            atr=data.ff[prev, s].atr,
                        )
                    )
                )
                for cur, s in zip(f, syms)
            ]
        idx = data.ff[d, SP]
        allowed = {
            "all": set(range(len(syms))),
            "ma50": {i for i, v in enumerate(f) if v.slope},
            "regime": set(range(len(syms))) if idx.regime else set(),
        }
        for n in [20, 60, 120]:
            allowed["rs" + str(n)] = {
                i for i, v in enumerate(f) if v.momentum[n] > idx.momentum[n]
            }
            ranking = sorted(
                range(len(syms)), key=lambda i: (-f[i].momentum[n], syms[i])
            )
            allowed["top4_" + str(n)] = set(ranking[:4])
            if n == 60:
                allowed["top2"] = set(ranking[:2])
        days.append((d, f, allowed, [data.div[s].get(d, 0) for s in syms], bars))
        prev = d
    return days
