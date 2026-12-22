"""Reconstruct fixed entries, check rules independently, and compare actual portfolios."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from pathlib import Path
from statistics import mean
import json
import sys

import numpy as np
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round8 import verify
from studies.cn_trade.strategies.round8 import CASES, Exit
from studies.cn_trade.validation.round1 import (
    START,
    REF,
    rows,
    save,
    same,
    activity,
    metrics,
)
from studies.cn_trade.validation.round2 import stats
from studies.cn_trade.validation.round4 import validate_orders
from studies.cn_trade.validation.replay_round2 import read_fills, audit
from studies.cn_trade.validation.replay_round3 import RoundThreeFill
from studies.cn_trade.validation.replay_round6 import ledger, verify_curve
from studies.cn_trade.validation.stability_round4 import sample_scores, sr


def check_switch(sim, buy, t):
    # Independent scalar walk on unadjusted OHLC, without the strategy's Trail or Turtle.
    s = t["symbol"]
    dates = sim.dates[s]
    raw = sim.h.daily[s].rows
    start = bisect_left(dates, t["entry"])
    events = sim.events[s]

    def adjust(v, old, new):
        for a in events:
            if old < a.ex <= new:
                v = round(v * a.multiplier, 10)
        return v

    cost = float(buy["fill_price"])
    stop = float(buy["stop"])
    prev = t["entry"]
    peak = line = 0.0
    armed = signal = exit_day = None
    reason = ""
    for j in range(start, len(dates)):
        d = dates[j]
        stop = adjust(stop, prev, d)
        cost = adjust(cost, prev, d)
        peak = max(adjust(peak, prev, d), raw[d][1])
        line = adjust(line, prev, d)
        prev = d
        close = raw[d][3]
        if close <= stop:
            reason = "fixed_stop"
        else:
            met = (
                peak >= cost * 1.1
                if t["case"] == "H10"
                else close >= round(cost * 1.1, 10)
            )
            if armed is None and met:
                armed = d
            if armed:
                line = max(line, peak * 0.9)
                if close <= line:
                    reason = "percent_trail"
            elif close < min(adjust(raw[x][2], x, d) for x in dates[j - 20 : j]):
                reason = "breakdown"
        if reason:
            signal = d
            for candidate in dates[j + 1 :]:
                if not any(
                    t["entry"] < a.ex <= candidate
                    and a.listing
                    and candidate < a.listing
                    and (a.bonus or a.transfer)
                    for a in events
                ):
                    exit_day = candidate
                    break
            break
    assert (armed, signal, exit_day) == (t["activated"], t["signal"], t["exit"]), (
        s,
        t,
        armed,
        signal,
        exit_day,
    )
    if exit_day:
        assert t["reason"] == reason
        same(t["exit_price"], raw[exit_day][0] * 0.9995)


def replay(sim, k, orders, cash, original=None):
    data = []
    for buy in orders:
        t = sim.play(buy, k, cash[buy["time"][:10]])
        assert not t["rights"]
        if original is not None:
            audit(original[buy["symbol"], buy["time"]], t)
        if k in ("H10", "C10"):
            check_switch(sim, buy, t)
        data.append(t)
    return data


def nav(c):
    return np.array([START] + [float(r["equity"]) for r in c])


def summarize(mode, k, series, trades, orders, days, periods):
    values = nav(series)
    assert values.min() > 0
    for v, r in zip(values[1:], series, strict=True):
        assert (
            abs(v - sum(float(r[f]) for f in ("cash", "market_value", "receivable")))
            < 1e-4
        )
    out = []
    for tag, (i, j) in periods.items():
        first, last = days[i], days[j - 1]
        z = series[i:j]
        measure = metrics(values[i : j + 1], days[i:j])
        sold = [t for t in trades if t["exit"] and first <= str(t["exit"]) <= last]
        a = activity(orders, z, first, last) if mode == "actual" else {}
        cash = [float(r["cash"]) for r in z]
        buys = sum(first <= str(t["entry"]) <= last for t in trades)
        if a:
            assert buys == a["buys"] and len(sold) == a["sells"]
        out.append(
            dict(
                mode=mode,
                case=k,
                period=tag,
                **measure,
                **stats(sold),
                buys=buys,
                usage=mean(float(r["market_value"]) / float(r["equity"]) for r in z),
                deficit=max(0, -min(cash)),
                short_days=sum(x < -0.0001 for x in cash),
                commission=a.get("commission"),
                slippage=a.get("slippage"),
            )
        )
    return out


def paired(anchor, control, test, period):
    for base, x in zip(control, test, strict=True):
        for key in ("symbol", "entry", "price", "shares", "cost"):
            assert base[key] == x[key]
    ix = [
        i for i, t in enumerate(control) if period == "all" or t["entry"].year >= 2022
    ]
    big = [i for i in ix if control[i]["exit"] and control[i]["peak_ret"] >= 0.3]
    gains = [test[i]["net"] - control[i]["net"] for i in ix]
    return dict(
        anchor=anchor,
        case=test[0]["case"],
        period=period,
        n=len(ix),
        mean_ret=mean(test[i]["ret"] for i in ix),
        marked_net=sum(test[i]["net"] for i in ix),
        changed=sum(test[i]["exit"] != control[i]["exit"] for i in ix),
        better=sum(x > 1e-6 for x in gains),
        worse=sum(x < -1e-6 for x in gains),
        delta=sum(gains),
        big=len(big),
        kept=sum(bool(test[i]["exit"]) and test[i]["ret"] >= 0.3 for i in big),
        open_big=sum(not test[i]["exit"] for i in big),
        big_net=sum(test[i]["net"] for i in big),
        big_delta=sum(test[i]["net"] - control[i]["net"] for i in big),
        activated=sum(bool(test[i]["activated"]) for i in ix),
    )


def contrast(paths, periods, plan):
    comparisons = []
    for tag, (i, j) in periods.items():
        for mode in ("actual", "fixed"):
            v = np.stack([paths[mode, k][i : j + 1] for k in CASES], axis=1)
            r = np.diff(v, axis=0) / v[:-1]
            scores = sr(r)
            sample = sample_scores(r, plan["block"], plan)
            for idx, k in enumerate(CASES[:-1]):
                lo, hi = np.quantile(sample[:, -1] - sample[:, idx], [0.025, 0.975])
                comparisons.append(
                    dict(
                        mode=mode,
                        period=tag,
                        control=k,
                        case="C10",
                        sharpe_diff=scores[-1] - scores[idx],
                        low=lo,
                        high=hi,
                    )
                )
    return comparisons


def main(run):
    verify(run)
    h, _ = load(run)
    sim = RoundThreeFill(h)
    sim.rule = Exit
    sim.day_idx = {d: i for i, d in enumerate(sim.days)}
    days = list(map(str, sim.days))
    split = days.index("2022-01-04")
    periods = dict(all=(0, len(days)), post=(split, len(days)))
    start = days.index("2019-04-08") + 1
    end = days.index("2020-03-27") + 1
    assert len(days) == 2417 and split == 1217 and days[split - 1] == "2021-12-31"
    plan = json.loads((run / "design.json").read_bytes())
    picks = rows(REF / "selections.csv")
    weeks = [r["effective"] for r in picks]
    pools = [set(r["symbols"].split(",")) for r in picks]

    def eligible(day):
        return pools[bisect_right(weeks, day) - 1]

    actions = defaultdict(list)
    for s, events in sim.events.items():
        actions[s] = [(str(a.ex), a.multiplier) for a in events]
    summaries = []
    paths = {}
    matched = []
    fixed = {}
    account = {}
    swap = {}
    records = []
    old = {
        (r["case"], r["period"]): r
        for r in rows(run.parent / "005/metrics/accounts.csv")
    }
    for k in CASES:
        src = run / "accounts" / k
        equity = rows(src / "equity_curve.csv")
        assert [r["time"][:10] for r in equity] == days
        orders = validate_orders(src, equity, eligible, 0.0005, actions)
        buys, trades, cash = read_fills(src)
        current = account[k] = replay(sim, k, buys, cash, trades)
        verify_curve(src, ledger(sim, current))
        paths["actual", k] = nav(equity)
        actual = summarize("actual", k, equity, current, orders, days, periods)
        info = json.loads((src / "summary.json").read_bytes())
        for source, field, scale in (
            ("annualized_pct", "annual", 100),
            ("sharpe", "sharpe", 1),
            ("max_drawdown_pct", "drawdown", 100),
            ("commission", "commission", 1),
        ):
            same(info[source], actual[0][field] * scale)
        if k != "C10":
            for row in actual:
                for name in (
                    "annual",
                    "sharpe",
                    "drawdown",
                    "ratio",
                    "peak30",
                    "keep30",
                ):
                    same(float(old[k, row["period"]][name]), row[name])
        summaries.extend(actual)
        if k == "S0":
            original, original_cash = buys, cash
            assert len(original) == 256
        fixed[k] = current if k == "S0" else replay(sim, k, original, original_cash)
        if k != "C10":
            frozen = rows(run.parent / "005/single" / f"{k}_fixed.csv")
            for x, y in zip(fixed[k], frozen, strict=True):
                assert x["symbol"] == y["symbol"] and str(x["entry"]) == y["entry"]
                assert str(x["exit"] or "") == y["exit"]
                same(x["net"], float(y["net"]))
        curve = ledger(sim, fixed[k])
        paths["fixed", k] = nav(curve)
        summaries.extend(summarize("fixed", k, curve, fixed[k], None, days, periods))
        for tag in periods:
            matched.append(paired("S0", fixed["S0"], fixed[k], tag))
        for t in fixed[k]:
            records.append(dict(anchor="S0", **t))
        if k in ("F10", "H10"):
            changed = replay(sim, "C10", buys, cash)
            swap[k] = nav(ledger(sim, changed))
            for tag in periods:
                matched.append(paired(k, current, changed, tag))
            for a, b in zip(current, changed, strict=True):
                records.extend([dict(anchor=k, **t) for t in (a, b)])
        print(
            k,
            len(current),
            "buys, daily cash, marks, receivables, orders, fixed replays checked",
            flush=True,
        )
    swap["S0"] = paths["fixed", "C10"]
    assert np.allclose(paths["fixed", "S0"], paths["actual", "S0"], rtol=0, atol=0.0001)
    intervals = contrast(paths, periods, plan)
    windows = []
    for (mode, k), v in paths.items():
        windows.append(
            dict(
                mode=mode,
                case=k,
                start=days[start - 1],
                end=days[end - 1],
                opening=v[start],
                closing=v[end],
                total=v[end] / v[start] - 1,
            )
        )
    effects = []
    for k in CASES[:-1]:
        for tag, (i, j) in {**periods, "same_dates": (start, end)}.items():
            lhs = paths["actual", "C10"]
            rhs = paths["actual", k]
            delta = (lhs[j] - lhs[i]) - (rhs[j] - rhs[i])
            direct = (swap[k][j] - swap[k][i]) - (rhs[j] - rhs[i])
            if tag == "all":
                m = next(
                    r
                    for r in matched
                    if r["anchor"] == k and r["period"] == tag and r["case"] == "C10"
                )
                assert abs(m["delta"] - direct) < 1e-4
            effects.append(
                dict(
                    control=k,
                    case="C10",
                    period=tag,
                    whole=delta,
                    exit_only=direct,
                    later=delta - direct,
                )
            )
    daily = [
        dict(day=d, **{f"{mode}_{k}": v[j] for (mode, k), v in paths.items()})
        for j, d in enumerate(days, 1)
    ]
    for f, table in [
        ("accounts", summaries),
        ("matched", matched),
        ("same_dates", windows),
        ("attribution", effects),
        ("intervals", intervals),
        ("daily", daily),
        ("fixed_trades", records),
    ]:
        save(run / f"{f}.csv", table)
    snap(
        run,
        "validation/round8.py",
        "validation/test_round8.py",
        *[f"validation/test_round{v}.py" for v in (2, 3)],
        *[f"validation/round{v}.py" for v in (1, 2, 4)],
        *[f"validation/replay_round{v}.py" for v in (2, 3, 5, 6)],
        "validation/stability_round4.py",
        *[f"strategies/round{v}.py" for v in (4, 5, 6)],
    )
    print(
        len(summaries),
        "period summaries",
        len(records),
        "paired rows",
        len(daily),
        "sessions",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
