"""Independent accounting, returns, fills and giveback for 45 full portfolios."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import sys
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import check, snap, calendar
from studies.cn_trade.strategies.round4 import CASES, SCENARIOS, FROZEN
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


def validate_orders(folder, curve, eligible, fee, actions):
    orders = rows(folder / "orders.csv")
    signals = rows(folder / "signals.csv")
    nav = {r["time"][:10]: float(r["equity"]) for r in curve}
    for s, o in zip(signals, orders, strict=True):
        sym = s["symbol"]
        day = s["time"][:10]
        assert (sym, s["side"], s["time"]) == (o["symbol"], o["side"], o["signal_time"])
        same(float(s["equity"]), nav[day])
        buy = s["side"] == "BUY"
        if buy:
            assert s["reason"] == "breakout" and sym in eligible(day)
            assert float(s["price"]) > float(s["channel"])
            risk = nav[day] * 0.01
            distance = 2 * float(s["atr"])
            same(float(s["risk"]), risk)
            same(float(s["stop_distance"]), distance)
            assert int(s["requested"]) == int(risk / distance / 100) * 100
        if o["status"] == "FILLED":
            t = o["time"][:10]
            assert t > day
            px = float(o["fill_price"])
            same(px, float(o["open_price"]) * (1 + fee if buy else 1 - fee))
            same(float(o["commission"]), px * int(o["filled"]) * fee)
            if buy:
                assert sym in eligible(t)
                for ex, multiplier in actions[sym]:
                    if day < ex <= t:
                        distance *= multiplier
                assert int(o["requested"]) == int(risk / distance / 100) * 100
                same(float(o["stop"]), max(0, px - distance))
    return orders


def measure(folder, key, fee, bars, idx, lookup, individual):
    # Process only ex records within each holding. No rights costs in this release's fills.
    events = defaultdict(list)
    for r in rows(folder / "entitlements.csv"):
        if r["kind"] == "ex":
            events[r["symbol"]].append(
                (idx[r["day"]], int(r["shares_added"]), float(r["dividend"]))
            )
    records = []
    checked = (
        {(t["symbol"], t["entry"]): t for t in rows(individual)} if individual else {}
    )
    for r in rows(folder / "trades.csv"):
        sym = r["symbol"]
        start = r["entry_time"][:10]
        end = r["exit_time"][:10]
        if not end:
            continue
        i, j = idx[start], idx[end]
        assert i < j and float(r["rights_cost"]) == 0
        shares = int(r["entry_shares"])
        cost = shares * float(r["entry_price"]) * (1 + fee)
        net = float(r["net_pnl"])
        same(net / cost, float(r["return_pct"]) / 100)
        peak = np.array([max(0.0, net)] * 2)
        values = bars[lookup[sym]]
        dividend = 0.0
        for d, added, paid in [*(a for a in events[sym] if i < a[0] <= j), (j, 0, 0.0)]:
            if d > i:
                maxima = values[i:d, 1:4:2].max(axis=0)
                peak = np.maximum(
                    peak, maxima * shares * (1 - fee) ** 2 + dividend - cost
                )
            shares += added
            dividend += paid
            i = d
        assert shares == int(r["shares"])
        same(dividend, float(r["dividends"]))
        lost, close_lost = peak - max(0.0, net)
        t = dict(
            case=key,
            symbol=sym,
            entry=start,
            exit=end,
            status="CLOSED",
            reason=r["exit_reason"],
            net=net,
            ret=net / cost,
            days=(date.fromisoformat(end) - date.fromisoformat(start)).days,
            peak=peak[0],
            close_peak=peak[1],
            peak_ret=peak[0] / cost,
            lost=lost,
            close_lost=close_lost,
            lost_pp=lost / cost,
        )
        if individual:
            other = checked[sym, start]
            assert other["exit"] == end
            for f in ("peak", "close_peak", "net", "ret"):
                same(t[f], float(other[f]))
        records.append(t)
    return records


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
    picks = rows(REF / "selections.csv")
    weeks = [r["effective"] for r in picks]
    previous = {
        (r["case"], r["period"]): r
        for r in rows(run.parent / "005/metrics/accounts.csv")
    }
    results = []
    closed = []
    daily = [dict(day=d) for d in dates]
    for tag, (bps, omit) in SCENARIOS.items():
        pools = [set(r["symbols"].split(",")) - set(omit) for r in picks]

        def eligible(day, pools=pools):
            return pools[bisect_right(weeks, day) - 1]

        for key in CASES:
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
            trades = measure(folder, key, bps / 10000, bars, idx, lookup, individual)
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
                if key in FROZEN and tag == "base":
                    for f in ("annual", "sharpe", "drawdown", "ratio", "close_ratio"):
                        same(item[f], float(previous[key, p][f]))
                results.append(item)
        print(tag, "checked", len(CASES), "portfolios")
    out = run / "metrics"
    out.mkdir()
    save(out / "accounts.csv", results)
    save(out / "daily.csv", daily)
    save(out / "closed.csv", closed)
    snap(
        run,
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
