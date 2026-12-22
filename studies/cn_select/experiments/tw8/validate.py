"""Independent input, ordering, fills, outcomes and aggregate cross-checks."""

from collections import defaultdict
from math import isclose
import json
from settings import ROOT, SRC, OUT, specs, read, digest
from returns import aligned
from picker import cross


def data(name):
    return read(OUT / (name + ".csv"))


def check_inputs():
    sha = json.loads((OUT / "inputs.json").read_text())
    for k, v in sha.items():
        assert digest(ROOT / k) == v, k
    old = {
        p.removeprefix("./"): v
        for v, p in (
            s.split(maxsplit=1)
            for s in (SRC / "previous.sha256").read_text().splitlines()
        )
    }
    for j in range(1, 101):
        assert digest(SRC / f"replay/{j}.csv") == old[f"input/replay/{j}.csv"]
        for f in ["equity_curve.csv", "trades.csv"]:
            name = f"random{j:03d}/" + f
            assert digest(SRC / "controls" / name) == old["output/unlimited/" + name]
    assert digest(SRC / "books.csv") == old["output/books.csv"]
    assert len(data("ledger_check")) == 30
    for q in data("ledger_check"):
        ledger = q["fund"] + "/" + q["key"] + "/" + q["file"]
        assert digest(OUT / ledger) == old["output/" + ledger] == q["sha256"]
    return len(sha)


def check_ranks():
    # Independently reconstruct the bonus directly in rank points using
    # the last completed weekly features, not the implementation's binary rank.
    ix, day, ret = aligned()
    groups = defaultdict(list)
    for row in data("base_candidates"):
        groups[row["week"]].append(row)
    assert len(groups) == 510
    expected = {
        (r["week"], r["key"]): r["ordered"].split(",") for r in data("base_weekly")
    }
    assert len(expected) == 2040
    for week, items in groups.items():
        assert len(items) == 30
        t = day[week]
        assert all(day[r["asof"]] == t - 1 for r in items)
        syms = [r["symbol"] for r in items]
        x = ret[[ix[s] for s in syms], t - 60 : t]
        corr = cross(x, x)
        for key in specs:
            cost = []
            for q in items:
                turn = float(q["prior60"]) < 0 and float(q["recent20"]) > 0
                confirm = turn and int(q["wins20"]) >= 3
                bonus = {
                    "TW8": 8 * confirm,
                    "TW4": 4 * confirm,
                    "T8": 8 * turn,
                    "R4_long": 0,
                }[key]
                cost.append(round(float(q["base_cost"]) - bonus, 10))
            chosen = []
            for _ in range(10):
                rest = [i for i in range(30) if i not in chosen]
                mx = {i: max((corr[i, j] for j in chosen), default=0) for i in rest}
                eligible = [i for i in rest if mx[i] <= 0.8] or [
                    i for i in rest if mx[i] == min(mx.values())
                ]
                chosen.append(min(eligible, key=lambda i: (cost[i], i)))
            assert [syms[i] for i in chosen] == expected[week, key], (week, key)
    return len(expected)


def check_books():
    summary = {(r["key"], r["fund"], r["period"]): r for r in data("summary")}
    jobs = data("runs")
    assert len(jobs) == 8 * (len({r["omit"] for r in jobs if r["omit"]}) + 1)
    books = {(q["job"], q["fund"], q["period"]): q for q in data("books")}
    assert len(books) == (len(jobs) + 200) * 3
    for j in jobs:
        a = books[j["job"], j["fund"], "full"]
        assert all(
            isclose(float(a[k]), float(j[v]), rel_tol=1e-8, abs_tol=1e-8)
            for k, v in [
                ("ret", "return_pct"),
                ("dd", "max_drawdown_pct"),
                ("sharpe", "sharpe"),
                ("balance", "final_equity"),
                ("open", "open"),
                ("closed", "closed"),
            ]
        )
        for r in read(OUT / j["fund"] / j["job"] / "trades.csv"):
            assert r["symbol"] not in j["omit"].split(",")
    for q in data("annotated"):
        assert q["asof"] < q["week"] <= q["signal"] < q["entry"]
        assert not q["exit"] or q["entry"] <= q["peak_date"] < q["exit"]
        if not q["exit"]:
            assert q["low"] == q["loss"] == ""
            continue
        assert (float(q["peak_pct"]) < 10 - 1e-9) == bool(int(q["low"]))
        assert int(q["low_loss"]) == int(q["loss"]) * int(q["low"])
        assert not int(q["low"]) or not q["day30"]
        assert not q["day100"] or q["day50"] and q["day30"]
    groups = {(r["ref"], r["fund"], r["period"], r["group"]): r for r in data("pairs")}
    for f in ("finite", "unlimited"):
        for p in ("2022+", "full", "2017-21"):
            for ref in ("R4_long", "TW4", "T8"):
                c = groups[ref, f, p, "common"]
                for k, g in [("TW8", "new"), (ref, "lost")]:
                    t = groups[ref, f, p, g]
                    r = summary[k, f, p]
                    for field in (
                        "closed",
                        "open",
                        "peak30",
                        "peak50",
                        "peak100",
                        "low",
                        "fast",
                    ):
                        assert int(t[field]) + int(c[field]) == int(r[field])
                    total = float(c["pnl" if k == "TW8" else "peer_pnl"]) + float(
                        t["pnl"]
                    )
                    assert isclose(total, float(r["pnl"]), abs_tol=0.001)
    for f in ("finite", "unlimited"):
        for k in specs:
            for p in ("2022+", "full", "2017-21"):
                rows = [
                    q
                    for q in data("cash_matches")
                    if q["key"] == k and q["fund"] == f and q["period"] == p
                ]
                t = summary[k, f, p]
                for m in (
                    "closed",
                    "open",
                    "loss",
                    "low_loss",
                    "low",
                    "peak30",
                    "peak50",
                    "peak100",
                ):
                    assert sum(int(q[m]) for q in rows) == int(t[m])
    assert len(data("intervals")) == 90
    return len(jobs)


result = dict(
    inputs=check_inputs(),
    independent_ranks=check_ranks(),
    new_replays=check_books(),
    previous_ledgers=30,
    controls_per_fund=100,
    prior_period_comparisons=618,
    matched_entries=len(data("annotated")),
    passed=[q["key"] for q in data("gates") if q["passed"] == "True"],
)
(OUT / "verification.json").write_text(json.dumps(result, indent=2))
print(result)
