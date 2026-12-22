"""Match entries across budgets, then compare selectors at identical buying power."""

from bisect import bisect_right
from statistics import mean
from settings import OUT, SRC, specs, read, write
import numpy as np

base = "R4_long"
funds = ("finite", "unlimited")
levels = (30, 50, 100)
all_trades = read(OUT / "trades.csv")
weeks = [r["effective"] for r in read(SRC / "cases" / base / "selections.csv")]
panel = {(r["week"], r["symbol"]): r for r in read(SRC / "cases_candidates.csv")}
groups, order_stats, changes, lines, uncertainty, by_turn = [], [], [], [], [], []
books = {}


def stats(rows):
    done = [r for r in rows if r["exit"]]
    n = len(done)
    row = dict(
        entries=len(rows),
        closed=n,
        open=len(rows) - n,
        mean_net_pct=mean(float(q["net_pct"]) for q in done) if n else "",
        win_pct=100 * sum(float(q["net_pct"]) > 0 for q in done) / n if n else "",
    )
    for v in levels:
        for typ, count in [
            ("peak", sum(bool(q[f"day{v}"]) for q in done)),
            ("net", sum(float(q["net_pct"]) >= v for q in done)),
        ]:
            row[f"{typ}{v}"] = count
            row[f"{typ}{v}_pct"] = 100 * count / n if n else ""
    return row


def post(rows):
    return [q for q in rows if q["entry"] >= "2022"]


for k in specs:
    lookups = {}
    for f in funds:
        orders = [
            q
            for q in read(OUT / f / k / "orders.csv")
            if q["side"] == "BUY" and q["status"] in ("FILLED", "REJECTED")
        ]
        buys = {(q["symbol"], q["time"][:10]): q for q in orders}
        assert len(orders) == len(buys)
        lookups[f] = buys
        active = [r for r in orders if r["time"][:4] >= "2022"]
        good = [r for r in active if r["status"] == "FILLED"]
        limited = sum(q["reason"] == "cash_limited" for q in good)
        reject = sum(q["reason"] == "insufficient_cash" for q in active)
        assert len(active) == len(good) + reject
        order_stats.append(
            dict(
                key=k,
                fund=f,
                attempts=len(active),
                full=len(good) - limited,
                limited=limited,
                reject=reject,
                entries=len(good),
            )
        )
        book = {
            (q["symbol"], q["entry"]): q
            for q in all_trades
            if q["key"] == k and q["fund"] == f
        }
        assert set(book) == {t for t, r in buys.items() if r["status"] == "FILLED"}
        books[k, f] = book
        for t, r in book.items():
            signal = buys[t]["signal_time"][:10]
            week = weeks[bisect_right(weeks, signal) - 1]
            p = panel[week, t[0]]
            r.update(
                signal=signal,
                week=week,
                turn20=int(float(p["rank_turn20"]) == 1),
                multi=int(float(p["rank_consistent"]) == 1),
            )
        for g in ("turn", "others", "multi", "not_multi"):
            col = "multi" if "multi" in g else "turn20"
            by_turn.append(
                dict(
                    key=k,
                    fund=f,
                    group=g,
                    **stats(
                        [
                            r
                            for r in post(book.values())
                            if r[col] == int(g in ("turn", "multi"))
                        ]
                    ),
                )
            )
    funded, free = books[k, "finite"], books[k, "unlimited"]
    for t, r in free.items():
        prior = lookups["finite"].get(t, {})
        if t in funded:
            bucket = "partial" if prior["reason"] == "cash_limited" else "full"
            assert (
                r["exit"] == funded[t]["exit"]
                and r["peak_pct"] == funded[t]["peak_pct"]
            )
        elif prior.get("reason") == "insufficient_cash":
            bucket = "refused"
        else:
            bucket = "shift"
        later = sorted(
            q["entry"]
            for q in funded.values()
            if q["symbol"] == r["symbol"]
            and r["entry"] < q["entry"] < (r["exit"] or "9999")
        )
        held = any(
            q["symbol"] == r["symbol"]
            and q["entry"] < r["entry"] < (q["exit"] or "9999")
            for q in funded.values()
        )
        r.update(bucket=bucket, later=later[0] if later else "", held=held)
    for t, r in funded.items():
        r.update(
            bucket=free[t]["bucket"] if t in free else "finite_only", later="", held=""
        )
    for g in [
        "full",
        "partial",
        "matched",
        "refused",
        "never",
        "later",
        "shift",
        "finite_only",
    ]:
        view = funded if g == "finite_only" else free
        selected = [
            q
            for q in post(view.values())
            if q["bucket"] == g
            or (g == "matched" and q["bucket"] in ("full", "partial"))
            or (g == "later" and q["bucket"] == "refused" and q["later"])
            or (
                g == "never"
                and q["bucket"] == "refused"
                and not q["later"]
                and not q["held"]
            )
        ]
        groups.append(dict(key=k, group=g, **stats(selected)))
    for f, view in [("finite", funded), ("unlimited", free)]:
        ref = books[base, f]
        for t, q in view.items():
            if t in ref:
                assert (
                    q["exit"] == ref[t]["exit"] and q["peak_pct"] == ref[t]["peak_pct"]
                )
            q["common"] = t in ref
            lines.append(q)
        for g, group in [
            ("shared", [q for t, q in view.items() if t in ref]),
            ("added", [q for t, q in view.items() if t not in ref]),
            ("removed", [q for t, q in ref.items() if t not in view]),
        ]:
            changes.append(dict(key=k, fund=f, group=g, **stats(post(group))))

# Pair all selectors on the same circular draw of 20 consecutive 3-month blocks.
# Retain clustered entry-month returns, including months with zero closed entries.
months = sorted({q["day"][:7] for q in read(SRC / "market.csv") if q["day"] >= "2022"})
assert len(months) == 60
rng = np.random.default_rng(517011)
sample = (rng.integers(0, 60, (10000, 20, 1)) + np.arange(3)) % 60
weights = np.array(
    [np.bincount(x, minlength=60) for x in sample.reshape(-1, 60)], float
)


def intervals(rows):
    x = np.zeros((60, 5))
    for q in post(rows):
        if q["exit"]:
            x[months.index(q["entry"][:7])] += [
                1,
                float(q["net_pct"]),
                *(100 * bool(q[f"day{v}"]) for v in levels),
            ]
    draws = weights @ x
    assert np.all(draws[:, 0] > 0)
    return x.sum(axis=0)[1:] / x.sum(axis=0)[0], draws[:, 1:] / draws[:, 0, None]


for f in funds:
    obs0, draw0 = intervals(books[base, f].values())
    for k in list(specs)[1:]:
        obs, draw = intervals(books[k, f].values())
        for j, v in enumerate(("mean_net_pct", "peak30", "peak50", "peak100")):
            low, high = np.percentile(draw[:, j] - draw0[:, j], [2.5, 97.5])
            uncertainty.append(
                dict(key=k, fund=f, metric=v, diff=obs[j] - obs0[j], low=low, high=high)
            )
for file, rows in [
    ("order_stats", order_stats),
    ("funding_matches", groups),
    ("differences", changes),
    ("matched_trades", lines),
    ("intervals", uncertainty),
    ("turn_groups", by_turn),
]:
    write(file + ".csv", rows)
print("Verified same-day entries and matched outcomes.", len(lines), "entries.")
