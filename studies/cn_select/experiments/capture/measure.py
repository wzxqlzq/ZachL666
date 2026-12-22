"""Join independent pool events to frozen fills. No ranking or order decisions here."""

from bisect import bisect_right
from statistics import mean, median
from collections import defaultdict, Counter
from itertools import groupby
from math import isclose
import csv
import json
import numpy as np
from settings import ROOT, SRC, OUT, read, write, specs, digest
from trade_review import detail, dates
from outcomes import subset, tag, stats

funds = ("finite", "unlimited")
periods = ("2022+", "full")


def key(q):
    return q["symbol"], q["entry"]


def percent(x, n):
    return 100 * x / n if n else ""


def brief(rows):
    done = [r for r in rows if r["exit"]]
    n = len(done)
    net = [r["net_pct"] for r in done]
    losses = [x for x in net if x < 0]
    winners = sum(bool(t["day50"]) for t in done)
    return dict(
        closed=n,
        open=len(rows) - n,
        peak50=winners,
        peak50_pct=percent(winners, n),
        net50=sum(x >= 50 for x in net),
        mean_net=mean(net) if n else "",
        median_net=median(net) if n else "",
        loss=len(losses),
        loss_pct=percent(len(losses), n),
        mean_loss=mean(losses) if losses else "",
        loss_drag=sum(losses) / n if n else "",
        low_loss=sum(r["low_loss"] for r in done),
        low_loss_pct=percent(sum(r["low_loss"] for r in done), n),
    )


def portfolio(f, k):
    folder = OUT / f / k
    trades = {}
    by_symbol = defaultdict(list)
    for raw in read(folder / "trades.csv"):
        q = detail(raw)
        q.update(tag(q))
        t = key(q)
        assert t not in trades
        trades[t] = q
        by_symbol[q["symbol"]].append(q)
    buys = {
        (q["symbol"], q["signal_time"][:10]): q
        for q in read(folder / "orders.csv")
        if q["side"] == "BUY"
    }
    assert len(trades) == sum(q["status"] == "FILLED" for q in buys.values())
    return trades, by_symbol, buys


hashes = json.loads((OUT / "inputs.json").read_text())
assert all(digest(ROOT / p) == h for p, h in hashes.items())
pool, per_symbol, buys = portfolio("pool", "W4")
proof = {key(q): q for q in read(OUT / "independent.csv")}
assert set(proof) == set(pool)
for t, r in pool.items():
    v = proof[t]
    assert v["day50"] == r["day50"] and abs(float(v["peak_pct"]) - r["peak_pct"]) < 1e-7
    assert isclose(float(v["net_pct"]), r["net_pct"], abs_tol=1e-8)
    assert v["exit"] == r["exit"] and v["asof"] < v["week"] <= v["signal"] < r["entry"]
    r.update(
        signal=v["signal"],
        week=v["week"],
        asof=v["asof"],
        location=float(v["location"]),
        repeated=int(v["repeat"]),
    )
for series in per_symbol.values():
    seq = sorted(series, key=lambda r: r["entry"])
    assert all(
        u["exit"] and u["exit"] <= v["signal"]
        for u, v in zip(seq[:-1], seq[1:], strict=True)
    )
ordered = sorted(pool.values(), key=lambda q: (q["entry"], q["symbol"]))
write("events.csv", ordered)
base = {p: subset(ordered, p) for p in periods}
total = {p: [r for r in base[p] if r["exit"] and r["day50"]] for p in periods}
write(
    "universe.csv",
    [
        dict(
            period=p,
            **brief(base[p]),
            open50=sum(bool(r["day50"]) and not r["exit"] for r in base[p]),
            distinct=len({q["symbol"] for q in total[p]}),
            repeat=sum(q["repeated"] for q in base[p]),
        )
        for p in periods
    ],
)
prior = {(q["key"], q["fund"], q["period"]): q for q in read(SRC / "summary.csv")}
rows = []
groups = []
capture = []
winners = []
actual = []
lookups = {}
evidence = []
for k in specs:
    selections = {
        r["effective"]: set(r["symbols"].split(","))
        for r in read(SRC / "schedules" / (k + ".csv"))
    }
    weeks = sorted(selections)
    for f in funds:
        book, by_s, orders = portfolio(f, k)
        lookups[k, f] = {}
        for v in ordered:
            t = key(v)
            s, d = t
            sig = v["signal"]
            assert v["week"] == weeks[bisect_right(weeks, sig) - 1]
            selected = s in selections[v["week"]]
            at_entry = s in selections[weeks[bisect_right(weeks, d) - 1]]
            q = orders.get((s, sig))
            held = next(
                (r for r in by_s[s] if r["entry"] <= sig < (r["exit"] or "9999")), None
            )
            match = book.get(t)
            if match:
                assert q and q["status"] == "FILLED" and selected and at_entry
                assert v["exit"] == match["exit"] and v["day50"] == match["day50"]
                why = "exact"
            elif held:
                why = "held"
            elif not selected:
                why = "not_selected"
            elif q and q["reason"] == "insufficient_cash":
                why = "cash"
                assert q["time"][:10] == d
            elif q and q["reason"] == "left_pool":
                why = "dropped"
            else:
                why = (q["reason"] or q["status"]) if q else "no_order"
            later = sorted(
                (r for r in by_s[s] if d < r["entry"] < (v["exit"] or "9999")),
                key=lambda r: r["entry"],
            )
            overlapping = [
                r
                for r in by_s[s]
                if max(d, r["entry"])
                < min((v["exit"] or "9999"), (r["exit"] or "9999"))
            ]
            at_peak = (
                any(
                    r["entry"] <= v["day50"] < (r["exit"] or "9999")
                    for r in overlapping
                )
                if v["day50"]
                else False
            )
            record = dict(
                key=k,
                fund=f,
                symbol=s,
                entry=d,
                signal=sig,
                week=v["week"],
                exit=v["exit"],
                first50=v["day50"],
                peak=v["peak_pct"],
                event_net=v["net_pct"],
                selected=int(selected),
                entry_list=int(at_entry),
                reason=why,
                filled=q["filled"] if q and why == "exact" else 0,
                partial=int(bool(q and q["reason"] == "cash_limited")),
                held_from=held["entry"] if held else "",
                later=later[0]["entry"] if later else "",
                overlapping=int(bool(overlapping)),
                held_at50=int(at_peak),
                later_hit50=int(any(r["day50"] for r in later)),
                actual_net=match["net_pct"] if match else "",
            )
            lookups[k, f][t] = record
            rows.append(record)
            if v["day50"]:
                winners.append(record)
        for p in periods:
            cohort = base[p]
            trace = lookups[k, f]
            exact = [v for v in cohort if trace[key(v)]["reason"] == "exact"]
            matched = brief(exact)
            target = total[p]
            seen = [v for v in cohort if v["day50"]]

            def hits(arr, trace=trace):
                return sum(trace[key(v)]["reason"] == "exact" for v in arr)

            count = Counter(trace[key(v)]["reason"] for v in target)
            win = hits(target)
            assert win == matched["peak50"]
            assert set(count) <= set(
                ["exact", "held", "cash", "not_selected", "dropped"]
            )
            common = dict(key=k, fund=f, period=p)
            capture.append(
                dict(
                    **common,
                    total=len(target),
                    winners=win,
                    rate=percent(win, len(target)),
                    not_selected=count["not_selected"],
                    held=count["held"],
                    cash=count["cash"],
                    dropped=count["dropped"],
                    missed=len(target) - win,
                    late=sum(
                        bool(trace[key(v)]["later"])
                        and trace[key(v)]["reason"] != "exact"
                        for v in target
                    ),
                    never=sum(not trace[key(v)]["overlapping"] for v in target),
                    participating=sum(trace[key(v)]["held_at50"] for v in target),
                    partial_wins=sum(trace[key(v)]["partial"] for v in target),
                    open_hits=hits(seen) - win,
                    seen_total=len(seen),
                    seen_rate=percent(hits(seen), len(seen)),
                    **matched,
                )
            )
            for why in (
                "exact",
                "not_selected",
                "held",
                "cash",
                "dropped",
                "all_missed",
            ):
                sub = [
                    v
                    for v in cohort
                    if (
                        trace[key(v)]["reason"] != "exact"
                        if why == "all_missed"
                        else trace[key(v)]["reason"] == why
                    )
                ]
                groups.append(dict(**common, reason=why, **brief(sub)))
            original = subset(book.values(), p)
            actual_hit = [v for v in original if v["exit"] and v["day50"]]
            assert all(
                not pool.get(key(v)) or pool[key(v)]["day50"] for v in actual_hit
            )
            summary = stats(original)
            obs = prior[k, f, p]
            for field in (
                "peak50",
                "low_loss",
                "closed",
                "open",
                "mean_net_pct",
                "losses",
                "pnl",
                "loss_pct",
            ):
                assert isclose(
                    float(obs[field]), summary[field], rel_tol=1e-9, abs_tol=1e-8
                )
            actual.append(
                dict(
                    **common,
                    **brief(original),
                    same=win,
                    off_date=len(actual_hit) - win,
                    ret=obs["ret"],
                    sharpe=obs["sharpe"],
                    dd=obs["dd"],
                    avg_usage=obs["avg_usage"],
                    rate=obs["rate"],
                )
            )
            assert len(actual_hit) >= win
            for q in actual_hit:
                if p == "full":
                    evidence.append(dict(key=k, fund=f, exact=int(key(q) in pool), **q))
write("attribution.csv", rows)
write("winner_audit.csv", winners)
write("capture.csv", capture)
write("by_reason.csv", groups)
write("actual.csv", actual)
write("actual_winners.csv", evidence)
print("Pool and observed trades fully reconciled", len(pool), len(rows))
# A miss in one funding model may reverse, e.g. because it already holds a different entry.
switch = []
changes = []
for p in periods:
    for k in specs:
        a, b = lookups[k, "finite"], lookups[k, "unlimited"]
        outcomes = Counter()
        for r in total[p]:
            t = key(r)
            why = a[t]["reason"], b[t]["reason"]
            outcomes[why] += 1
            if p == "full":
                changes.append(
                    dict(
                        key=k,
                        symbol=t[0],
                        entry=t[1],
                        exit=r["exit"],
                        signal=r["signal"],
                        first50=r["day50"],
                        peak_pct=r["peak_pct"],
                        net_pct=r["net_pct"],
                        finite=why[0],
                        unlimited=why[1],
                        partial=a[t]["partial"],
                        selected=a[t]["selected"],
                        later=a[t]["later"],
                        held_from=a[t]["held_from"],
                        held_at50=a[t]["held_at50"],
                    )
                )
        for (u, v), n in sorted(outcomes.items()):
            switch.append(dict(period=p, key=k, finite=u, unlimited=v, n=n))
        assert sum(outcomes.values()) == len(total[p])
write("transitions.csv", switch)
write("winner_matrix.csv", changes)

# Original control fills only. Their CN_10 selection pool is broader than W4.
random = []
check = {(r["fund"], r["period"], r["key"]): r for r in read(SRC / "books.csv")}
with (SRC / "control_entries.csv").open(encoding="utf-8-sig") as fp:
    for (f, i), block in groupby(
        csv.DictReader(fp), key=lambda r: (r["fund"], int(r["trial"]))
    ):
        holdings = {key(q): q for q in block}
        for p in periods:
            old = check[f, p, f"random{i:03d}"]
            closed = [q for q in subset(holdings.values(), p) if q["exit"]]
            assert len(closed) == int(old["closed"])
            assert isclose(
                mean(float(q["net_pct"]) for q in closed),
                float(old["mean_net_pct"]),
                abs_tol=1e-9,
            )
            common = [r for r in base[p] if key(r) in holdings]
            assert all(r["exit"] == holdings[key(r)]["exit"] for r in common)
            hit = sum(r["exit"] != "" and bool(r["day50"]) for r in common)
            random.append(
                dict(
                    fund=f,
                    trial=i,
                    period=p,
                    winners=hit,
                    rate=percent(hit, len(total[p])),
                    **brief(common),
                )
            )
assert len(random) == 400
write("control_trials.csv", random)
random_summary = []
for f in funds:
    for p in periods:
        vals = [q for q in random if q["fund"] == f and q["period"] == p]
        assert len(vals) == 100
        v = [q["winners"] for q in vals]
        random_summary.append(
            dict(
                fund=f,
                period=p,
                total=len(total[p]),
                median=median(v),
                min=min(v),
                max=max(v),
                rate=100 * median(v) / len(total[p]),
                p10=np.percentile(v, 10),
                p90=np.percentile(v, 90),
                matched=median(q["closed"] for q in vals),
                zero=sum(q["closed"] == 0 for q in vals),
            )
        )
write("controls.csv", random_summary)

features = []
intervals = []
for p in periods:
    seq = base[p]
    months = sorted(set(d[:7] for d in dates if p == "full" or d >= "2022"))
    assert len(months) % 3 == 0
    mat = np.zeros((len(months), 2, 3))
    for is_high in (0, 1):
        z = [q for q in seq if int(q["location"] > 0.5) == is_high]
        features.append(
            dict(period=p, group="above" if is_high else "rest", **brief(z))
        )
        for q in z:
            if q["exit"]:
                mat[months.index(q["entry"][:7]), is_high] += [
                    1,
                    100 * bool(q["day50"]),
                    q["net_pct"],
                ]
    rng = np.random.default_rng(909)
    draws = []
    for _ in range(40):
        idx = (
            rng.integers(0, len(months), (250, len(months) // 3, 1)) + np.arange(3)
        ) % len(months)
        w = np.array(
            [np.bincount(ix, minlength=len(months)) for ix in idx.reshape(250, -1)]
        )
        x = (w @ mat.reshape(len(months), 6)).reshape(250, 2, 3)
        assert x[:, :, 0].min() > 0
        agg = x[:, :, 1:] / x[:, :, :1]
        draws.append(agg[:, 1] - agg[:, 0])
    sample = np.concatenate(draws, axis=0)
    for j, field in enumerate(("peak50_pct", "mean_net")):
        lo, hi = np.percentile(sample[:, j], [2.5, 97.5])
        intervals.append(
            dict(
                period=p,
                metric=field,
                diff=features[-1][field] - features[-2][field],
                lo=lo,
                hi=hi,
            )
        )
write("location.csv", features)
write("location_ci.csv", intervals)
print(
    "Verified 100 pairs of control archives, both periods; tested only mean close location."
)
