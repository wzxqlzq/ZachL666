"""Verify accounts, match calendar PnL and isolate exit timing from later orders."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from pathlib import Path
from statistics import mean, median
import json
import sys
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import check, snap, calendar
from studies.cn_trade.experiments.round1 import DATA
from studies.cn_trade.strategies.round6 import NAMES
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
from studies.cn_trade.validation.round4 import validate_orders, measure
from studies.cn_trade.validation.diagnose_round5 import follow
from vnpy_research.data.actions import load_actions
from studies.manage import digest


def ids(records):
    index = {(t["symbol"], t["entry"]): t for t in records}
    assert len(index) == len(records)
    return index


def decompose(base, fixed, actual, p):
    """PnL on calendar days, including the slice's opening inventory."""
    b, f, a = map(ids, (base, fixed, actual))
    assert b.keys() == f.keys()
    field = {"all": "net", "post": "post_pnl", "pre": "prior"}[p]

    def value(d, u):
        return float(d[u][field])

    def eligible(d):
        return {
            u
            for u, t in d.items()
            if p == "all"
            or (p == "post" and (not t["exit"] or t["exit"] >= "2022"))
            or (p == "pre" and t["entry"] < "2022")
        }

    ex = sum(value(f, u) - value(b, u) for u in b)
    size = sum(value(a, u) - value(f, u) for u in a.keys() & f.keys())
    add = sum(value(a, u) for u in a.keys() - f.keys())
    miss = -sum(value(f, u) for u in f.keys() - a.keys())
    diff = sum(value(a, u) for u in a) - sum(value(b, u) for u in b)
    assert abs(ex + size + add + miss - diff) < 1e-4

    def entered(d):
        return {u for u in d if p == "all" or (u[1] >= "2022") == (p == "post")}

    ai, bi = entered(a), entered(b)
    return dict(
        delta=diff,
        exit_effect=ex,
        residual=diff - ex,
        size=size,
        added=add,
        foregone=miss,
        buys=len(ai),
        base_buys=len(bi),
        overlap=len(ai & bi),
        new=len(ai - bi),
        missed=len(bi - ai),
        active=len(eligible(a)),
    )


def matched(trades, tag, p):
    t = trades["B"]
    for v in trades.values():
        assert len(v) == len(t)
        for b, x in zip(t, v, strict=True):
            for field in (
                "entry",
                "price",
                "symbol",
                "shares",
                "buy_signal",
                "s_ratio",
                "d_ratio",
            ):
                assert b[field] == x[field]
    ix = [
        i
        for i, r in enumerate(t)
        if p == "all" or (r["entry"] >= "2022") == (p == "post")
    ]
    closed = {i for i in ix if all(x[i]["exit"] for x in trades.values())}
    green = [i for i in ix if all(x[i]["post_end"] for x in trades.values())]
    joint = []
    out = []
    for k, records in trades.items():
        joint.append(
            dict(anchor=tag, period=p, case=k, **follow([records[i] for i in green]))
        )
        for name in ("all", "s_ratio", "d_ratio"):
            use = (
                ix
                if name == "all"
                else [i for i in ix if t[i][name] and float(t[i][name]) > 1]
            )
            common = [records[i] for i in use if i in closed]
            keep = [records[i] for i in use]
            r = [float(x["ret"]) for x in keep]
            gain = [float(records[i]["ret"]) - float(t[i]["ret"]) for i in use]
            st = stats(common)
            out.append(
                dict(
                    anchor=tag,
                    period=p,
                    case=k,
                    group=name,
                    n=len(use),
                    marked=mean(r),
                    median=median(r),
                    difference=mean(gain),
                    better=sum(g > 1e-10 for g in gain),
                    worse=sum(g < -1e-10 for g in gain),
                    changed=sum(records[i]["exit"] != t[i]["exit"] for i in use),
                    open=sum(not x["exit"] for x in keep),
                    days=mean(int(x["days"]) for x in keep),
                    sessions=mean(int(x["sessions"]) for x in keep),
                    common=len(common),
                    closed_ret=st["avg_ret"],
                    ratio=st["ratio"],
                )
            )
    return out, joint


def main(run):
    check(run)
    _, sessions, index, stocks = calendar()
    dates = list(map(str, sorted(sessions)))
    split = bisect_left(dates, "2022")
    assert (len(dates), split, dates[split - 1]) == (2417, 1217, "2021-12-31")
    periods = {"all": (0, len(dates)), "post": (split, len(dates)), "pre": (0, split)}
    daily = [dict(day=d) for d in dates]
    picks = rows(REF / "selections.csv")
    weeks = [x["effective"] for x in picks]
    pools = [set(r["symbols"].split(",")) for r in picks]

    def eligible(day):
        return pools[bisect_right(weeks, day) - 1]

    idx = {str(d): i for d, i in index.items()}
    lookup = {s: i for i, s in enumerate(stocks)}
    bars = np.load(run / "cache/daily.npy", mmap_mode="r", allow_pickle=False)
    actions = defaultdict(list)
    for d, events in sorted(
        load_actions(DATA, set(stocks), min(index), max(index)).items()
    ):
        for action in events:
            actions[action.symbol].append((str(d), action.multiplier))
    previous = {
        r["period"]: r
        for r in rows(run.parent / "006/metrics/accounts.csv")
        if r["case"] == "F10" and r["scenario"] == "base"
    }
    actual = {k: rows(run / f"single/{k}.csv") for k in NAMES}
    locked = {
        tag: {k: rows(run / f"single/{tag}_{k}.csv") for k in NAMES}
        for tag in ("fixed", "turtle")
    }
    summaries = []
    ledgers = {}
    errors = []
    for k in NAMES:
        src = run / "accounts" / k
        curve = rows(src / "equity_curve.csv")
        assert [x["time"][:10] for x in curve] == dates
        orders = validate_orders(src, curve, eligible, 0.0005, actions)
        checked = measure(src, k, 0.0005, bars, idx, lookup, None)
        single = ids(actual[k])
        for x in checked:
            r = single[x["symbol"], x["entry"]]
            assert r["exit"] == x["exit"]
            for f in ("net", "peak", "close_peak"):
                errors.append(abs(x[f] - float(r[f])))
        assert (
            len(checked) == sum(t["status"] == "CLOSED" for t in actual[k])
            and max(errors) < 1e-6
        )
        summary = json.loads((src / "summary.json").read_bytes())
        shadow = rows(run / f"single/curve_{k}.csv")
        assert [r["day"] for r in shadow] == dates
        for mode, c, t in [
            ("actual", curve, actual[k]),
            ("fixed", shadow, locked["fixed"][k]),
        ]:
            values = np.array([START] + [float(x["equity"]) for x in c])
            assert values.min() > 0
            ledgers[mode, k] = values
            for d, x, v in zip(daily, c, values[1:], strict=True):
                assert (
                    abs(
                        v
                        - sum(
                            float(x[f]) for f in ("cash", "market_value", "receivable")
                        )
                    )
                    < 1e-4
                )
                d[mode + "_" + k] = v
            for p, (i, j) in periods.items():
                left, right = dates[i], dates[j - 1]
                m = metrics(values[i : j + 1], dates[i:j])
                sold = [r for r in t if left <= r["exit"] <= right]
                wins = [r for r in sold if float(r["net"]) > 0]
                cash = [float(x["cash"]) for x in c[i:j]]
                usage = mean(
                    float(x["market_value"]) / float(x["equity"]) for x in c[i:j]
                )
                item = dict(
                    mode=mode,
                    case=k,
                    period=p,
                    **m,
                    **stats(sold),
                    **follow(wins),
                    sessions=mean(int(r["sessions"]) for r in sold),
                    buys=sum(left <= r["entry"] <= right for r in t),
                    usage=usage,
                    short_days=sum(v < -0.0001 for v in cash),
                    deficit=max(0, -min(cash)),
                    positions=c[j - 1]["positions"],
                    rejected=None,
                    partial=None,
                )
                if mode == "actual":
                    act = activity(orders, c[i:j], left, right)
                    item.update(rejected=act["rejected"], partial=act["partial"])
                    assert item["buys"] == act["buys"]
                    if p == "all":
                        same(m["annual"] * 100, summary["annualized_pct"])
                        same(m["sharpe"], summary["sharpe"])
                        same(m["drawdown"] * 100, summary["max_drawdown_pct"])
                if k == "B":
                    for f in (
                        "annual",
                        "sharpe",
                        "drawdown",
                        "ratio",
                        "avg_hold",
                        "close_ratio",
                    ):
                        same(item[f], float(previous[p][f]))
                summaries.append(item)
    details = []
    pairs = []
    post = []
    for p, (i, j) in periods.items():
        for k in NAMES:
            x = decompose(actual["B"], locked["fixed"][k], actual[k], p)

            def profit(mode, key, i=i, j=j):
                nav = ledgers[mode, key]
                return nav[j] - nav[i]

            assert abs(x["delta"] - profit("actual", k) + profit("actual", "B")) < 1e-4
            assert (
                abs(x["exit_effect"] - profit("fixed", k) + profit("actual", "B"))
                < 1e-4
            )
            details.append(dict(period=p, case=k, **x))
        for tag, t in locked.items():
            o, q = matched(t, tag, p)
            pairs += o
            post += q
    design = json.loads((run / "design.json").read_bytes())
    for f, v in design["controls"].items():
        assert digest(run.parent / "006" / f) == v
    out = run / "metrics"
    out.mkdir()
    for name, data in [
        ("accounts", summaries),
        ("daily", daily),
        ("attribution", details),
        ("matched", pairs),
        ("common_follow", post),
    ]:
        save(out / f"{name}.csv", data)
    snap(
        run,
        "validation/round6.py",
        "validation/round2.py",
        "validation/round4.py",
        "validation/diagnose_round5.py",
    )
    print(
        len(summaries),
        "summaries",
        len(pairs),
        "matched groups",
        "max abs independent profit error",
        max(errors),
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
