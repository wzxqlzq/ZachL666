"""Two prespecified periods. No scores or rules change in response to these diagnostics."""

from bisect import bisect_right
from itertools import groupby
import csv
import json
from statistics import median
import numpy as np
from settings import ROOT, SRC, OUT, specs, read, write, digest
from trade_review import dates, detail
from outcomes import tag, stats, subset
from returns import aligned
from correlation import cross

funds = ["finite", "unlimited"]
pers = {"2022+": dates.index("2022-01-04"), "full": 0}
refs = ["R4_long", "TW8"]
assert len(dates) == 2417 and pers["2022+"] == 1217
weeks = {}
calendar = {}
for k in specs:
    schedule = read(OUT / "schedules" / (k + ".csv"))
    weeks[k] = {r["effective"]: set(r["symbols"].split(",")) for r in schedule}
    calendar[k] = sorted(weeks[k])
assert all(calendar[k] == calendar["DS4"] for k in specs)


def verify_scores():
    # Reproduce the contraction ranking by pairwise comparisons on an
    # independent scalar calculation. Test dates and exact weekly membership.
    idx, day, returns = aligned()
    from math import isfinite, sqrt

    def down(seq):
        return sqrt(sum(min(x, 0.0) ** 2 for x in seq) / len(seq))

    n = neutral = 0
    with (
        (SRC / "base_candidates.csv").open(encoding="utf-8-sig") as fp,
        (OUT / "scores.csv").open(encoding="utf-8-sig") as log,
    ):
        observed = csv.DictReader(log)
        for week, block in groupby(csv.DictReader(fp), key=lambda r: r["week"]):
            items = list(block)
            t = day[week]
            symbols = [r["symbol"] for r in items]
            x = returns[[idx[s] for s in symbols], t - 60 : t]
            ratios = []
            for row, y in zip(items, x, strict=True):
                assert day[row["asof"]] == t - 1
                valid = all(isfinite(v) for v in y[-50:])
                prev = down(y[-50:-10]) if valid else 0
                ratios.append(down(y[-10:]) / prev if prev else None)
            values = [z for z in ratios if z is not None]
            costs = []
            for z, row in zip(ratios, items, strict=True):
                q = next(observed)
                assert q["week"] == week and q["symbol"] == row["symbol"]
                assert int(q["selected"]) == int(q["symbol"] in weeks["DS4"][week])
                if z is None:
                    assert not q["ratio"]
                    neutral += 1
                else:
                    assert np.isclose(z, float(q["ratio"]), atol=1e-12)
                score = (
                    0.5
                    if z is None or len(values) < 2
                    else (
                        sum(v < z for v in values)
                        + 0.5 * (sum(v == z for v in values) - 1)
                    )
                    / (len(values) - 1)
                )
                assert abs(4 * score - float(q["cost_add"])) < 1e-10
                costs.append(round(float(row["base_cost"]) + 4 * score, 10))
                n += 1
            corr = cross(x, x)
            chosen = []
            for _ in range(10):
                avail = [j for j in range(30) if j not in chosen]
                mx = {i: max((corr[i, j] for j in chosen), default=0.0) for i in avail}
                ok = [i for i in avail if mx[i] <= 0.8] or [
                    i for i in avail if mx[i] == min(mx.values())
                ]
                chosen.append(min(ok, key=lambda j: (costs[j], j)))
            assert set(symbols[j] for j in chosen) == weeks["DS4"][week]
        assert next(observed, None) is None and n == 15300
    return n, neutral


def sharpe(r):
    return np.sqrt(252) * np.mean(r) / np.std(r, ddof=1)


ends = [
    j + 1
    for j, d in enumerate(dates)
    if j + 1 == len(dates) or d[:7] != dates[j + 1][:7]
]
old = {(q["key"], q["fund"], q["period"]): q for q in read(SRC / "summary.csv")}
controls = read(SRC / "books.csv")
checks = json.loads((OUT / "inputs.json").read_text())
assert all(digest(ROOT / k) == v for k, v in checks.items())
scored, neutral = verify_scores()
print("Independent score checks", scored, neutral)
books = {}
results = {}
windows = []
alltrades = []
for k in specs:
    for f in funds:
        folder = OUT / f / k
        curve = read(folder / "equity_curve.csv")
        assert [q["time"][:10] for q in curve] == dates
        nav = np.array([1e7] + [float(r["equity"]) for r in curve])
        exposure = np.array([float(r["usage_pct"]) for r in curve])
        daily = np.diff(nav) / nav[:-1]
        buys = {
            (q["symbol"], q["time"][:10]): q
            for q in read(folder / "orders.csv")
            if q["side"] == "BUY" and q["status"] in ("FILLED", "REJECTED")
        }
        trades = {}
        for raw in read(folder / "trades.csv"):
            r = detail(raw)
            t = (r["symbol"], r["entry"])
            order = buys[t]
            sig = order["signal_time"][:10]
            week = calendar[k][bisect_right(calendar[k], sig) - 1]
            assert (
                r["symbol"] in weeks[k][week]
                and week <= sig < r["entry"]
                and t not in trades
            )
            r.update(**tag(r), signal=sig, week=week, fill=order["reason"] or "full")
            trades[t] = r
            alltrades.append(dict(key=k, fund=f, **r))
        assert set(trades) == {t for t, q in buys.items() if q["status"] == "FILLED"}
        assert abs(1e7 + sum(r["pnl"] for r in trades.values()) - nav[-1]) < 0.001
        books[k, f] = trades
        for p, a in pers.items():
            ret = daily[a:]
            eq = nav[a:]
            vals = []
            for b in ends:
                if b - 756 >= a:
                    s = sharpe(daily[b - 756 : b])
                    vals.append(s)
                    windows.append(
                        dict(
                            key=k,
                            fund=f,
                            period=p,
                            start=dates[b - 756],
                            end=dates[b - 1],
                            sharpe=s,
                        )
                    )
            assert len(vals) == (23 if a else 83)
            hit = sum(s > 1 for s in vals)
            local = subset(trades.values(), p)
            orders = [q["reason"] for (s, d), q in buys.items() if d >= dates[a]]
            row = dict(
                key=k,
                fund=f,
                period=p,
                **stats(local),
                ret=100 * (eq[-1] / eq[0] - 1),
                annual=100 * ((eq[-1] / eq[0]) ** (252 / len(ret)) - 1),
                sharpe=sharpe(ret),
                dd=100 * (eq / np.maximum.accumulate(eq) - 1).min(),
                avg_usage=exposure[a:].mean(),
                hits=hit,
                windows=len(vals),
                rate=100 * hit / len(vals),
                minimum=min(vals),
                rejected=orders.count("insufficient_cash"),
                partial=orders.count("cash_limited"),
            )
            if k in refs:
                for field, v in row.items():
                    if field in old[k, f, p] and field not in ("key", "fund", "period"):
                        assert np.isclose(
                            v, float(old[k, f, p][field]), atol=1e-7, rtol=1e-9
                        ), (k, f, p, field, v, old[k, f, p][field])
            results[k, f, p] = row
for f in funds:
    for p in pers:
        original = old["random", f, p]
        row = {col: original.get(col, "") for col in next(iter(results.values()))}
        raw = [q for q in controls if q["fund"] == f and q["period"] == p]
        assert len(raw) == 100 and len({q["key"] for q in raw}) == 100
        for col in raw[0]:
            if col not in ("key", "fund", "period"):
                assert np.isclose(
                    median(float(x[col]) for x in raw), float(row[col]), atol=1e-9
                )
        results["random", f, p] = row
write(
    "summary.csv",
    [results[k, f, p] for p in pers for f in funds for k in [*specs, "random"]],
)
write("trades.csv", alltrades)
write("rolling.csv", windows)
print("Account checks passed for 4 reference accounts and fixed random medians.")

paired, delta, details = [], [], []
for f in funds:
    for ref in refs:
        a = books["DS4", f]
        b = books[ref, f]
        groups = {"common": [], "new": [], "lost": []}
        for t in sorted(a.keys() | b.keys()):
            g = "common" if t in a and t in b else ("new" if t in a else "lost")
            row = (a if t in a else b)[t]
            if g == "common":
                assert (
                    row["exit"] == b[t]["exit"] and row["peak_pct"] == b[t]["peak_pct"]
                )
            other = ref if t in a else "DS4"
            grouped = dict(
                **row, peer_selected=int(row["symbol"] in weeks[other][row["week"]])
            )
            groups[g].append(grouped)
            if g != "common":
                details.append(dict(ref=ref, fund=f, group=g, **grouped))
        for p in pers:
            info = {}
            for g, z in groups.items():
                entries = subset(z, p)
                info[g] = dict(
                    ref=ref,
                    fund=f,
                    period=p,
                    group=g,
                    peer_selected=sum(r["peer_selected"] for r in entries if r["exit"]),
                    **stats(entries),
                )
                paired.append(info[g])
            for key, g in [("DS4", "new"), (ref, "lost")]:
                for col in ("closed", "open", "peak50", "low_loss", "loss"):
                    assert info["common"][col] + info[g][col] == results[key, f, p][col]
            main = results["DS4", f, p]
            base = results[ref, f, p]
            changed = [
                len(weeks["DS4"][d] - weeks[ref][d])
                for d in calendar["DS4"]
                if p == "full" or d >= "2022"
            ]
            delta.append(
                dict(
                    ref=ref,
                    fund=f,
                    period=p,
                    weeks=len(changed),
                    changed=sum(m > 0 for m in changed),
                    added=sum(changed),
                    kept50=info["common"]["peak50"],
                    ref50=base["peak50"],
                    new50=info["new"]["peak50"],
                    lost50=info["lost"]["peak50"],
                    retention=100 * info["common"]["peak50"] / base["peak50"],
                    low_delta=main["low_loss_pct"] - base["low_loss_pct"],
                    net_delta=main["mean_net_pct"] - base["mean_net_pct"],
                    passed=main["low_loss_pct"] < base["low_loss_pct"]
                    and main["mean_net_pct"] >= base["mean_net_pct"]
                    and not info["lost"]["peak50"],
                )
            )
write("pairs.csv", paired)
write("different.csv", details)
write("comparison.csv", delta)

# Paired joint circular entry-month blocks, same calendar draws for all strategies.
boot = []
for p, start in pers.items():
    months = sorted({d[:7] for d in dates[start:]})
    assert len(months) % 3 == 0
    for f in funds:
        mat = np.zeros((len(months), 3, 3))
        for i, k in enumerate(specs):
            for q in subset(books[k, f].values(), p):
                if q["exit"]:
                    mat[months.index(q["entry"][:7]), i, :] += [
                        1,
                        100 * q["low_loss"],
                        q["net_pct"],
                    ]
        draws = []
        rng = np.random.default_rng(707)
        for _ in range(40):
            ix = (
                rng.integers(0, len(months), (250, len(months) // 3, 1)) + np.arange(3)
            ) % len(months)
            weights = np.array(
                [np.bincount(r, minlength=len(months)) for r in ix.reshape(250, -1)]
            )
            v = (weights @ mat.reshape(len(months), 9)).reshape(250, 3, 3)
            assert np.min(v[:, :, 0]) > 0
            draws.append(v[:, :, 1:] / v[:, :, :1])
        sims = np.concatenate(draws, axis=0)
        for j, ref in enumerate(refs):
            for i, col in enumerate(["low_loss_pct", "mean_net_pct"]):
                diff = sims[:, 2, i] - sims[:, j, i]
                lo, hi = np.percentile(diff, [2.5, 97.5])
                boot.append(
                    dict(
                        ref=ref,
                        fund=f,
                        period=p,
                        metric=col,
                        delta=results["DS4", f, p][col] - results[ref, f, p][col],
                        lo=lo,
                        hi=hi,
                    )
                )
write("paired_ci.csv", boot)
report = dict(
    scores=scored,
    neutral=neutral,
    reference_exports=20,
    replays=6,
    weekly_books=510,
    control_pairs=100,
    entries=len(alltrades),
    gate={
        k: float(results[k, "finite", "full"]["dd"]) >= -25
        and all(
            results[k, "finite", p]["rate"] >= 80
            and results[k, "finite", p]["sharpe"] > 1
            for p in pers
        )
        for k in specs
    },
    primary=all(
        d["passed"] for d in delta if d["ref"] == "R4_long" and d["fund"] == "finite"
    ),
)
(OUT / "verification.json").write_text(json.dumps(report, indent=2))
print(report)
