"""Validate all paths and decompose differences in post-2021 cumulative returns."""

import json
import math
from collections import defaultdict
from statistics import mean, stdev, median
from hashlib import sha256
from settings import ROOT, SRC, OUT, BASE, read, write, specs


def close(x, y):
    assert math.isclose(float(x), float(y), rel_tol=1e-9, abs_tol=1e-6), (x, y)


def get(name):
    return read(OUT / (name + ".csv"))


def run():
    for p, expected in json.loads((OUT / "inputs.json").read_text()).items():
        assert sha256((ROOT / p).read_bytes()).hexdigest() == expected
    for target in (OUT / "cases/R4_long").glob("*.csv"):
        assert target.read_bytes() == (SRC / target.name).read_bytes()
    assert (OUT / "verified_random_hits.csv").read_bytes() == (
        SRC / "verified_random_hits.csv"
    ).read_bytes()
    manifest = json.loads((SRC / "source.json").read_text())
    for name, expected in manifest["sha256"].items():
        assert sha256((SRC / name).read_bytes()).hexdigest() == expected
    prev = {q["week"]: q["ordered"].split(",") for q in read(SRC / "ordered.csv")}
    weekly = {(r["key"], r["week"]): r for r in get("cases_weekly")}
    assert len(prev) == 510 and len(weekly) == 510 * len(specs)
    check_ranks(weekly)
    trades = get("trade_details")
    periods = {(r["key"], r["period"]): r for r in get("comparison")}
    daily = get("daily_roles")
    post = {}
    for k in specs:
        p = OUT / "cases" / k
        for sel in read(p / "selections.csv"):
            d = sel["effective"]
            q = weekly[k, d]
            assert q["asof"] == sel["as_of"] < d
            names = set(sel["symbols"].split(","))
            assert len(names) == 10 and names == set(q["ordered"].split(","))
            assert set(prev[d]) - names == set(filter(None, q["removed"].split(",")))
            assert names - set(prev[d]) == set(filter(None, q["added"].split(",")))
        path = read(p / "equity_curve.csv")
        for d, ref in zip([r for r in daily if r["key"] == k], path, strict=True):
            assert d["day"] == ref["time"][:10]
            close(
                float(d["shared_value"]) + float(d["added_value"]), ref["market_value"]
            )
        st = json.loads((p / "summary.json").read_text())
        for f in ["sharpe", "closed", "open"]:
            close(st[f], periods[k, "all"][f])
        for per, a, b in [("all", 0, 2417), ("pre", 0, 1217), ("post", 1217, 2417)]:
            nav = [float(path[a - 1]["equity"]) if a else 1e7] + [
                float(q["equity"]) for q in path[a:b]
            ]
            ret = [v / u - 1 for u, v in zip(nav[:-1], nav[1:], strict=True)]
            z = periods[k, per]
            close(100 * (nav[-1] / nav[0] - 1), z["ret"])
            close(mean(ret) * math.sqrt(252) / stdev(ret), z["sharpe"])
            high = nav[0]
            dd = 0
            for v in nav:
                high = max(high, v)
                dd = min(dd, v / high - 1)
            close(100 * dd, z["dd"])
            entries = [
                r
                for r in trades
                if r["key"] == k and z["start_day"] <= r["entry"] <= z["end_day"]
            ]
            closed = [r for r in entries if r["exit"]]
            assert len(closed) == int(z["closed"]) and len(entries) == int(z["entries"])
            for v in ["30", "50", "100"]:
                for f in ["peak", "net"]:
                    n1 = sum(float(q[f + "_pct"]) >= int(v) - 1e-9 for q in closed)
                    close(n1, z[f + v])
                    close(n1 * 100 / len(closed), z[f + v + "pct"])
            if per == "post":
                post[k] = {
                    (r["symbol"], r["entry"]): dict(
                        r, contribution=100 * float(r["pnl"]) / nav[0]
                    )
                    for r in entries
                }
    # Exact additive split in percentage points (includes open-mark changes).
    results = []
    ledger = []
    base = post["R4_long"]
    for k in list(specs)[1:]:
        flags = defaultdict(float)
        num = defaultdict(int)
        for pair in sorted(base.keys() | post[k].keys()):
            source = base.get(pair)
            actual = post[k].get(pair)
            delta = (actual["contribution"] if actual else 0) - (
                source["contribution"] if source else 0
            )
            if source and actual:
                kind = "matched"
            elif actual:
                kind = "new_" + actual["role"]
            else:
                kind = (
                    "removed"
                    if pair[0] in weekly[k, source["week"]]["removed"].split(",")
                    else "other_missing"
                )
            flags[kind] += delta
            num[kind] += 1
            ledger.append(
                dict(
                    key=k,
                    symbol=pair[0],
                    entry=pair[1],
                    kind=kind,
                    delta=delta,
                    base_weight=source["weight"] if source else "",
                    base_ret=source["net_pct"] if source else "",
                    actual_weight=actual["weight"] if actual else "",
                    actual_ret=actual["net_pct"] if actual else "",
                )
            )
        total = float(periods[k, "post"]["ret"]) - float(
            periods["R4_long", "post"]["ret"]
        )
        flags["carry"] = total - sum(flags.values())
        for kind in [
            "matched",
            "removed",
            "other_missing",
            "new_shared",
            "new_added",
            "carry",
        ]:
            results.append(
                dict(
                    key=k,
                    kind=kind,
                    n=num[kind] if kind != "carry" else "",
                    points=flags[kind],
                    gap=total,
                )
            )
        close(sum(flags.values()), total)
    write("return_bridge.csv", results)
    write("trade_differences.csv", ledger)
    ref = read(SRC / "verified_random_hits.csv")
    trial = read(BASE / "CN_10_trials.csv")
    for period, label in [("full", "all"), ("2022+", "post"), ("2017-21", "pre")]:
        group = [q for q in ref if q["period"] == period]
        assert len(group) == 100
        for q in group:
            if label == "all":
                r = trial[int(q["selector"]) - 1]
                close(q["closed"], r["closed"])
                close(q["open"], r["open"])
        for v in ["30", "50", "100"]:
            close(
                median(float(q["peak" + v + "_pct"]) for q in group),
                periods["random", label]["peak" + v + "pct"],
            )
    for r in get("restart"):
        p = read(OUT / "restart" / r["key"] / "equity_curve.csv")
        assert len(p) == 2417 and all(float(z["equity"]) == 1e7 for z in p[:1217])
        close(100 * (float(p[-1]["equity"]) / 1e7 - 1), r["ret"])
    for r in get("stress"):
        path = OUT / "exclude" / (r["key"] + "_" + r["test"])
        assert all(
            q["symbol"] not in r["symbol"].split(",") for q in read(path / "trades.csv")
        )
    assert len(get("restart")) == len(specs) and len(get("stress")) == 4 * len(specs)
    for row in get("exclude_weekly"):
        assert not set(row["ordered"].split(",")) & set(row["excluded"].split(","))
    for row in get("signal_details"):
        if row["state"] == "turn":
            assert float(row["prior60pct"]) < 0 < float(row["recent20pct"])
    print(
        "Verified 16 main accounts, 16 same-capital 2022 starts, 32 stock exclusions, 100 frozen controls,",
        len(trades),
        "trades.",
    )


def check_ranks(weekly):
    from returns import aligned
    import numpy as np

    ix, dates, r = aligned()
    panels = defaultdict(list)
    for row in get("cases_candidates"):
        panels[row["week"]].append(row)
        assert row["asof"] < row["week"]
        for n in (10, 20, 30):
            earlier = float(row["prior" + str(80 - n)])
            latest = float(row["recent" + str(n)])
            close(float(row["relative"]), (1 + earlier) * (1 + latest) - 1)
            assert (row["rank_turn" + str(n)] == "1") == (earlier < 0 < latest)
        assert int(row["held"]) <= int(row["observed"]) <= int(row["bars"]) - 75
        close(float(row["rate"]), (int(row["held"]) + 1) / (int(row["observed"]) + 2))
        assert (row["rank_absolute"] == "1") == (
            row["rank_turn20"] == "1" and float(row["stock20"]) > 0
        )
        assert (row["rank_consistent"] == "1") == (
            row["rank_turn20"] == "1" and int(row["wins20"]) >= 3
        )
    assert len(panels) == 510
    for d, rows in panels.items():
        assert len(rows) == 30
        cutoff = median(float(x["v80"]) for x in rows)
        rates = [float(x["rate"]) for x in rows]
        for x in rows:
            cond = (
                float(x["v80"]) <= cutoff
                and float(x["ma20"]) > float(x["ma_lag10"]) <= float(x["ma_lag20"])
                and float(x["recent20"]) > 0
            )
            assert (x["rank_lowturn"] == "1") == cond
            r0 = float(x["rate"])
            close(
                float(x["rank_reliable"]),
                1 + sum(v > r0 for v in rates) + (rates.count(r0) - 1) / 2,
            )
        syms = [x["symbol"] for x in rows]
        assert len(set(syms)) == 30
        j = dates[d]
        assert j == dates[rows[0]["asof"]] + 1
        v = r[[ix[s] for s in syms], j - 60 : j]
        # Independent pairwise calculation, using valid observations on both sides.
        corr = np.ones((30, 30))
        good = np.isfinite(v)
        for a in range(30):
            partial = good[a] & good
            valid = partial.sum(axis=1)
            u = np.where(partial, v[a], 0)
            x = np.where(partial, v, 0)
            u = np.where(
                partial,
                u - u.sum(axis=1, keepdims=True) / np.maximum(valid, 1)[:, None],
                0,
            )
            x = np.where(
                partial,
                x - x.sum(axis=1, keepdims=True) / np.maximum(valid, 1)[:, None],
                0,
            )
            scale = np.linalg.norm(u, axis=1) * np.linalg.norm(x, axis=1)
            np.divide(
                (u * x).sum(axis=1),
                scale,
                out=corr[a],
                where=(valid >= 48) & (scale * valid > 1.0e-14),
            )
        for key, (f, w) in specs.items():
            scores = [
                round((float(q["base_cost"]) - 1) * 29, 6)
                + (w * (float(q["rank_" + f]) - 1) if w else 0)
                for q in rows
            ]
            chosen = []
            for _ in range(10):
                remaining = [i for i in range(30) if i not in chosen]
                mx = {
                    i: max((corr[i, h] for h in chosen), default=-1) for i in remaining
                }
                ok = [i for i in remaining if mx[i] <= 0.80]
                if not ok:
                    ok = [i for i in remaining if mx[i] == min(mx.values())]
                chosen.append(min(ok, key=lambda i: scores[i]))
            assert [syms[i] for i in chosen] == weekly[key, d]["ordered"].split(","), (
                d,
                key,
            )
    print("All weekly ranking decisions confirmed")


if __name__ == "__main__":
    run()
