"""Independent streaming checks against frozen NAV records and attribution rows."""

from collections import defaultdict
import csv
import json
from math import fsum, sqrt
from pathlib import Path
from statistics import median
import sys
from studies.manage import digest, verify


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check(x, y):
    assert abs(float(x) - float(y)) < 1e-10, (x, y)


def lows(x):
    peak = x[0]
    for nav in x:
        peak = max(nav, peak)
        yield (nav - peak) / peak


def validate(prior, run):
    assert __debug__ and prior == Path("results/cn_cross/004")
    assert run.resolve().parent == prior.resolve().parent and not run.is_symlink()
    assert (
        verify("cn_cross") == json.loads((run / "run.json").read_bytes())["references"]
    )
    stamps = json.loads((run / "inputs.json").read_bytes())
    assert digest(prior / "CSI300_cross_risk.zip") == stamps["archive"]
    root = run / "tables"
    prices = {}
    dates = None
    for scenario, bp in stamps["risk_bp"].items():
        for c in "ABCD":
            curve = read(prior / "accounts" / scenario / c / "equity_curve.csv")
            d = ["2016-12-30"] + [r["time"][:10] for r in curve]
            if dates is None:
                dates = d
            assert d == dates
            nav = [1e7] + [float(r["equity"]) for r in curve]
            prices[str(bp), c] = nav
            for r, dd in zip(curve, list(lows(nav))[1:], strict=True):
                check(dd * 100, r["drawdown_pct"])
    ix = {d: i for i, d in enumerate(dates)}
    assert len(ix) == 2418
    regions = {"all": (0, 2417), "pre": (0, 1217), "post": (1217, 2417)}
    for year in range(2017, 2027):
        byyear = [i for i, d in enumerate(dates) if d.startswith(str(year))]
        regions[str(year)] = (min(byyear) - 1, max(byyear))
    stats = {}
    for row in read(root / "risk.csv"):
        key = (row["bp"], row["case"], row["period"])
        assert key not in stats
        stats[key] = row
        nav = prices[key[:2]]
        s, e = regions[key[2]]
        path = nav[s : e + 1]
        dd = list(lows(path))
        i = ix[row["peak"]]
        j = ix[row["trough"]]
        assert s <= i <= j <= e and nav[i] == max(nav[s : j + 1])
        assert int(row["peak_to_low"]) == j - i
        check(min(dd), row["mdd"])
        check(nav[j] / nav[i] - 1, row["mdd"])
        rec = next((k for k in range(j + 1, len(nav)) if nav[k] >= nav[i]), None)
        assert row["recovered"] == (dates[rec] if rec else "")
        check(min(list(lows(nav))[s + 1 : e + 1]), row["carried"])
        check(sqrt(fsum(t * t for t in dd) / (e - s)), row["rms"])
        check(
            min(nav[k] / nav[k - 20] - 1 for k in range(s + 20, e + 1)), row["worst20"]
        )
        tail = sorted((nav[k] - nav[k - 1]) / nav[k - 1] for k in range(s + 1, e + 1))[
            : (e - s + 19) // 20
        ]
        check(fsum(tail) / len(tail), row["tail5"])
        check(path[-1] / path[0] - 1, row["total"])
    assert len(stats) == 260

    grouped = defaultdict(dict)
    for row in read(root / "windows.csv"):
        b, pair, p, length = (row[x] for x in ("bp", "pair", "period", "window"))
        k = (b, pair, p, length)
        f, t = pair.split("-")
        end = ix[row["end"]]
        start = end - int(length)
        assert end not in grouped[k]
        for case, field in [(f, "fixed"), (t, "turtle")]:
            check(min(lows(prices[b, case][start : end + 1])), row[field])
        check(float(row["fixed"]) - float(row["turtle"]), row["gap"])
        grouped[k][end] = float(row["gap"])
    n = sum(map(len, grouped.values()))
    assert len(grouped) == 60
    for row in read(root / "pooled.csv"):
        b, pair, p, w = (row[x] for x in ("bp", "pair", "period", "window"))
        s, e = regions[p]
        g = grouped.pop((b, pair, p, w))
        assert set(g) == {
            j
            for j in range(s + int(w), e + 1)
            if j == e or dates[j + 1][:7] != dates[j][:7]
        }
        check(median(g.values()), row["median"])
        check(fsum(g.values()) / len(g), row["average"])
        assert len(g) == int(row["n"]) and sum(x > 1e-10 for x in g.values()) == int(
            row["better"]
        )
    assert not grouped

    def group(r):
        return tuple(r[f] for f in ("bp", "pair", "period", "anchor", "peak", "trough"))

    details = read(root / "contributions.csv")
    for row in details:
        grouped.setdefault(group(row), []).append(row)
    assert len(grouped) == 60
    for row in read(root / "episodes.csv"):
        b, pair, p, anchor, start, stop = group(row)
        target = stats[b, anchor, p]
        assert (start, stop) == (target["peak"], target["trough"])
        trades = grouped.pop(group(row))
        for col, account, leg in zip(
            ("f", "t"), pair.split("-"), ("fixed", "turtle"), strict=True
        ):
            nav = prices[b, account]
            check(nav[ix[stop]] / nav[ix[start]] - 1, row[leg])
            check(fsum(float(r["profit_" + col]) for r in trades), row[leg])
            check(
                fsum(sorted(float(r["weight_" + col]) for r in trades)[-3:]),
                row["top3_" + col],
            )
            for term, old in [("initial", True), ("later", False)]:
                check(
                    fsum(
                        float(r["profit_" + col])
                        for r in trades
                        if (r["buy"] <= start) == old
                    ),
                    row[term + "_" + col],
                )
        for name in ("timing", "size", "only_f", "only_t", "delta"):
            check(fsum(float(t[name]) for t in trades), row[name])
        check(
            float(row["timing"])
            + float(row["size"])
            + float(row["only_f"])
            - float(row["only_t"]),
            row["delta"],
        )
    assert not grouped
    result = {
        "profiles": len(stats),
        "window_pairs": n,
        "matched_episodes": 60,
        "attribution_rows": len(details),
        "verified_daily_drawdowns": len(prices) * (len(dates) - 1),
        "code": digest(Path(__file__)),
        "tables": {f.name: digest(f) for f in sorted(root.glob("*.csv"))},
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    validate(*map(Path, sys.argv[1:]))
