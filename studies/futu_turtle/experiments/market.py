"""US-only frozen chart input. No I/O outside the named run and verified input."""

import csv, json, math, hashlib
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from vnpy_research.markets import MARKETS

RULE = MARKETS["US"]
NY = RULE.tz
SYMS = ["US.TSLA", "US.NVDA", "US.LLY", "US.AAPL"]
SP = "US.SP500"
START, END = date(2025, 1, 1), date(2026, 12, 21)
BASE = Path(__file__).resolve().parents[1]
SOURCE = BASE / "strategies/strategy_v8_2.py"


def save(path, obj):
    with path.open("x") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, allow_nan=False, default=str)


def rows(path, records):
    if not records:
        return
    with path.open("x", newline="") as f:
        out = csv.DictWriter(f, fieldnames=list(records[0]))
        out.writeheader()
        out.writerows(records)


def load(ref, out):
    manifest = json.loads((ref / "us_manifest.json").read_text())
    sessions = RULE.sessions(START, END)
    warm = RULE.sessions(date(2024, 6, 1), START - timedelta(days=1))
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    quality = []
    adjustments = []
    hist = {}
    hours = {}
    div = {}
    gaps = []
    for s in [*SYMS, SP]:
        for tf in ["1d"] if s == SP else ["1d", "1h"]:
            hourly = tf == "1h"
            p = ref / f"{s}.{tf}.json"
            assert digest(p) == manifest[p.name]["sha256"]
            data = json.loads(p.read_bytes())["chart"]["result"][0]
            meta = data["meta"]
            a = data["indicators"]["quote"][0]
            assert (
                meta["exchangeTimezoneName"] == "America/New_York"
                and meta["currency"] == "USD"
            )
            assert meta["symbol"] == ("^GSPC" if s == SP else s.split(".")[1])
            table = {}
            for i, ts in enumerate(data["timestamp"]):
                t = datetime.fromtimestamp(ts, NY)
                key = t if hourly else t.date()
                o, h, l, c, v = [
                    a[k][i] for k in ("open", "high", "low", "close", "volume")
                ]
                if not hourly and c is None and key == END:
                    # Last daily close is null in this release. Require independent fields to agree.
                    last = json.loads((ref / f"{s}.1h.json").read_bytes())["chart"][
                        "result"
                    ][0]
                    stamp = datetime.fromtimestamp(meta["regularMarketTime"], NY)
                    assert stamp.date() == END and stamp >= sessions[END][-1].end
                    assert (
                        datetime.fromtimestamp(last["timestamp"][-1], NY)
                        == sessions[END][-1].end
                    )
                    c = meta["regularMarketPrice"]
                    assert abs(c - last["indicators"]["quote"][0]["close"][-1]) < 0.005
                    adjustments.append(
                        dict(
                            symbol=s,
                            date=key,
                            field="close",
                            source="meta.regularMarketPrice + 16:00 quote",
                            value=c,
                        )
                    )
                if not all(
                    x is not None and math.isfinite(x) and x > 0
                    for x in [o, h, l, c, v]
                ):
                    continue
                if not l <= min(o, c) <= max(o, c) <= h:
                    continue
                bar = SimpleNamespace(
                    o=round(o, 4), h=round(h, 4), l=round(l, 4), c=round(c, 4)
                )
                if key in table:
                    assert table[key] == bar
                table[key] = bar
            if hourly:
                expected = [slot.start for slots in sessions.values() for slot in slots]
                hours[s] = table
            else:
                hist[s] = table
                expected = list(sessions)
                if s != SP:
                    assert all(x in table for x in list(warm)[-120:])
                    assert len([d for d in table if d < START]) >= 120
                    events = data.get("events", {})
                    assert all(
                        datetime.fromtimestamp(e["date"], NY).date() < START
                        for e in events.get("splits", {}).values()
                    )
                    div[s] = {
                        datetime.fromtimestamp(e["date"], NY).date(): e["amount"]
                        for e in events.get("dividends", {}).values()
                    }
                    assert all(d in table for d in div[s] if START <= d <= END)
            missing = [x for x in expected if x not in table]
            gaps.extend(dict(symbol=s, period=tf, missing=x) for x in missing)
            rate = 1 - len(missing) / len(expected)
            quality.append(
                dict(
                    symbol=s,
                    period=tf,
                    expected=len(expected),
                    valid=len(expected) - len(missing),
                    coverage=rate,
                )
            )
            assert rate >= 0.95 and (hourly or not missing), (s, tf, missing[:4])
            if hourly:
                assert all(
                    any(slot.start in table for slot in slots)
                    for slots in sessions.values()
                )
    rows(out / "data_quality.csv", quality)
    rows(out / "missing.csv", gaps)
    rows(out / "close_provenance.csv", adjustments)
    save(out / "data_manifest.json", manifest)
    # Adjust only earlier data at ex-date. Orders/marks always use raw prices.
    features = {}
    for s in SYMS:
        series = []
        ema = None
        for d, b in sorted(hist[s].items()):
            if d in div[s] and series:
                factor = 1 - div[s][d] / series[-1].c
                for old in series:
                    old.h *= factor
                    old.l *= factor
                    old.c *= factor
                ema *= factor
            if d in sessions:
                tr = [
                    max(pre.c, cur.h) - min(pre.c, cur.l)
                    for pre, cur in zip(series[-15:], series[-14:])
                ]
                features[d, s] = SimpleNamespace(
                    high=[x.h for x in series[-20:][::-1]],
                    low=[x.l for x in series[-20:][::-1]],
                    atr=round(sum(tr) / 14, 8),
                    ema=ema,
                )
            series.append(SimpleNamespace(h=b.h, l=b.l, c=b.c))
            ema = b.c if ema is None else ema + (b.c - ema) / 45
    return SimpleNamespace(
        sessions=sessions, hours=hours, daily=hist, features=features, div=div
    )


def validate_feed(data, ref, out):
    obs = json.loads((ref / "us_observations.json").read_text())
    daily = []
    hourly = []
    for k, (entry, exit_, atr) in obs["daily"].items():
        day, s = k.split()
        d = date.fromisoformat(day)

        def delta(x):
            f = data.features[x, s]
            return [
                round(a - b, 5)
                for a, b in zip(
                    [max(f.high), min(f.low[:10]), f.atr], [entry, exit_, atr]
                )
            ]

        prev = max(x for x in data.sessions if x < d)
        diff = delta(d)
        lag = delta(prev)
        daily.append(
            dict(
                date=day,
                symbol=s,
                entry_diff=diff[0],
                exit_diff=diff[1],
                atr_diff=diff[2],
                ema_diff=round(data.features[d, s].ema - obs["ema"][k], 5)
                if k in obs["ema"]
                else "",
                match="prior_day"
                if max(map(abs, diff)) <= 0.03
                else "extra_day"
                if max(map(abs, lag)) <= 0.03
                else "other",
            )
        )
    for k, (hi, lo) in obs["hour"].items():
        day, t, s = k.split()
        now = datetime.fromisoformat(day + " " + t).replace(tzinfo=NY)
        match = "other"
        for lag in [1, 2]:
            source = now - timedelta(hours=lag)
            bar = data.hours[s].get(source)
            if (
                source.date() == now.date()
                and bar
                and max(abs(hi - bar.h), abs(lo - bar.l)) <= 0.03
            ):
                match = "prior_bar" if lag == 1 else "extra_bar"
                break
        hourly.append(dict(time=now, symbol=s, match=match))
    rows(out / "daily_check.csv", daily)
    rows(out / "hourly_check.csv", hourly)
    from collections import Counter

    return {
        name: dict(Counter(r["match"] for r in table))
        for name, table in [("daily", daily), ("hourly", hourly)]
    }
