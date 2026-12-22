"""Independent accounting, returns, fills and giveback for 35 full portfolios."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
import json
from pathlib import Path
import sys
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import check, snap, calendar
from studies.cn_trade.strategies.round5 import NAMES, SCENARIOS, CONTROLS
from studies.cn_trade.validation.round1 import (
    rows,
    save,
    same,
    metrics,
    activity,
    REF,
    START,
)
from studies.cn_trade.validation.round2 import stats
from studies.manage import digest
from studies.cn_trade.experiments.round1 import DATA
from vnpy_research.data.actions import load_actions


from studies.cn_trade.validation.round4 import validate_orders, measure
from studies.cn_trade.strategies.round5 import load_panel
from statistics import stdev, median
from math import sqrt


def audit_panel(run, bars, actions, index):
    """Reconstruct the four lagged metrics with a second, sequential implementation."""
    panel = load_panel(run)
    assert (
        digest(run / "volatility.npz")
        == json.loads((run / "features.json").read_bytes())["sha256"]
    )
    checks = 0
    for s, j in panel.sym.items():
        events = dict(actions[s])
        history = []
        rets = []
        ew = None
        for d, i in index.items():
            if d in panel.day and len(rets) >= 20:
                z = panel.values[panel.day[d], j]
                same(z[2], sqrt(ew))
                if panel.day[d] % 47 == 0 or d.isoformat() in events:
                    high, low, close = np.array(history[-21:]).T
                    tr = [
                        max(a - b, abs(a - c), abs(b - c))
                        for a, b, c in zip(high[1:], low[1:], close[:-1], strict=True)
                    ]
                    same(z[0], sum(tr) / 20 / close[-1])
                    same(z[1], stdev(rets[-20:]))
                    same(z[3], sqrt(sum(min(x, 0) ** 2 for x in rets[-20:]) / 20))
                    checks += 1
            if d.isoformat() in events:
                factor = events[d.isoformat()]
                history = [tuple(v * factor for v in t) for t in history[-21:]]
            if bars[j, i, 4] == 0:
                continue
            today = tuple(float(x) for x in bars[j, i, 1:4])
            if history:
                r = today[2] / history[-1][2] - 1
                rets.append(r)
                if len(rets) == 20:
                    ew = sum(x * x for x in rets) / 20
                elif len(rets) > 20:
                    ew = 0.94 * ew + 0.06 * r * r
            history.append(today)
    for d, i in panel.day.items():
        for j in range(4):
            same(
                panel.medians[i, j],
                median(panel.values[i, panel.sym[s], j] for s in panel.ranks[d]),
            )
    print(
        checks,
        "stock-days with all four metrics checked, all daily medians and lagged EWMA checked",
    )


def main(run):
    check(run)
    _, sessions, index, symbols = calendar()
    dates = list(map(str, sorted(sessions)))
    split = bisect_left(dates, "2022")
    assert (len(dates), split, dates[split - 1]) == (2417, 1217, "2021-12-31")
    periods = {"all": (0, len(dates)), "post": (split, len(dates)), "pre": (0, split)}
    idx = {str(d): i for d, i in index.items()}
    lookup = {s: i for i, s in enumerate(symbols)}
    path = run / "cache/daily.npy"
    assert digest(path) == json.loads((run / "inputs.json").read_bytes())["cached"]
    bars = np.load(path, mmap_mode="r", allow_pickle=False)
    actions = defaultdict(list)
    events = load_actions(DATA, set(symbols), min(index), max(index))
    for day in sorted(events):
        for e in events[day]:
            actions[e.symbol].append((str(day), e.multiplier))
    audit_panel(run, bars, actions, index)
    picks = rows(REF / "selections.csv")
    weeks = [r["effective"] for r in picks]
    previous = {
        (r["scenario"], r["case"], r["period"]): r
        for r in rows(run.parent / "006/metrics/accounts.csv")
    }
    results = []
    errors = []
    closed = []
    daily = [dict(day=d) for d in dates]
    for tag, (bps, omit) in SCENARIOS.items():
        pools = [set(r["symbols"].split(",")) - set(omit) for r in picks]

        def eligible(day, pools=pools):
            return pools[bisect_right(weeks, day) - 1]

        for key in NAMES:
            folder = run / "accounts" / tag / key
            curve = rows(folder / "equity_curve.csv")
            assert [r["time"][:10] for r in curve] == dates
            for r in curve:
                same(
                    sum(float(r[x]) for x in ("cash", "market_value", "receivable")),
                    float(r["equity"]),
                )
            nav = np.array([START] + [float(r["equity"]) for r in curve])
            for d, v in zip(daily, nav[1:], strict=True):
                d[tag + "_" + key] = v
            orders = validate_orders(folder, curve, eligible, bps / 10000, actions)
            individual = run / "single" / (key + ".csv") if tag == "base" else None
            trades = measure(folder, key, bps / 10000, bars, idx, lookup, None)
            if individual:
                actual = {(r["symbol"], r["entry"]): r for r in rows(individual)}
                for t in trades:
                    x = actual[t["symbol"], t["entry"]]
                    assert t["exit"] == x["exit"]
                    same(t["net"], float(x["net"]))
                    same(t["ret"], float(x["ret"]))
                    for f in ("peak", "close_peak"):
                        # Subtraction of large notional cash flows differs by floating-point rounding.
                        errors.append(abs(t[f] - float(x[f])))
                        assert errors[-1] < 1e-6

            closed.extend(dict(scenario=tag, **t) for t in trades)
            sm = json.loads((folder / "summary.json").read_bytes())
            assert len(trades) == sm["closed"]
            for p, (i, j) in periods.items():
                left, right = dates[i], dates[j - 1]
                a = metrics(nav[i : j + 1], dates[i:j])
                sub = [r for r in trades if left <= r["exit"] <= right]
                item = dict(
                    scenario=tag,
                    case=key,
                    period=p,
                    **a,
                    **stats(sub),
                    **activity(orders, curve[i:j], left, right),
                    ending_open=int(curve[j - 1]["positions"]),
                )
                if p == "all":
                    same(a["annual"] * 100, sm["annualized_pct"])
                    same(a["drawdown"] * 100, sm["max_drawdown_pct"])
                    same(a["sharpe"], sm["sharpe"])
                    assert item["buys"] == sm["closed"] + sm["open"]
                if key in CONTROLS:
                    for f in ("annual", "sharpe", "drawdown", "ratio", "close_ratio"):
                        same(item[f], float(previous[tag, CONTROLS[key], p][f]))
                results.append(item)
        print(tag, "checked", len(NAMES), "portfolios")
    print("Max absolute high/close reconstruction difference (CNY)", max(errors))
    out = run / "metrics"
    out.mkdir()
    save(out / "accounts.csv", results)
    save(out / "daily.csv", daily)
    save(out / "closed.csv", closed)
    snap(
        run,
        "validation/round5.py",
        "validation/test_round5.py",
        "validation/round4.py",
        "validation/round2.py",
        "validation/test_round4.py",
        "validation/test_round2.py",
        "validation/test_round1.py",
        "validation/test_round3.py",
    )
    print(len(results), "summaries", len(closed), "closed trades")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
