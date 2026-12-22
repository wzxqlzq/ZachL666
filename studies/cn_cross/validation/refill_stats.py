"""Compare full-account outcomes against direct marginal P&L from added shares."""

from collections import Counter, defaultdict
import json
from math import fsum
from pathlib import Path
import sys
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.replay import REF, ROOT
from studies.cn_cross.validation.metrics import performance, rolling, interval, BLOCKS
from studies.cn_cross.validation.refill import check

PERIODS = {"all": "2017", "post": "2022"}
FIRST = "2019-04-08"
LAST = "2020-03-27"


def attribution(left, right, start, p, capital, other, meta):
    suffix = "_post" if p == "post" else ""

    def weight(t, key, den):
        return float(t[key + suffix]) / den if t else 0.0

    amounts = defaultdict(float)
    items = []
    for key in sorted(left.keys() | right.keys()):
        x = left.get(key)
        y = right.get(key)
        if x and y:
            assert x["exit"] == y["exit"] and x["first_px"] == y["first_px"], (x, y)
        if (x or y)["exit"] and (x or y)["exit"] < start:
            continue
        category = "common" if x and y else "new" if x else "miss"
        extra = weight(x, "extra", capital)
        net = weight(x, "first", capital) - weight(y, "profit", other)
        amounts["extra"] += extra
        amounts[category] += net
        items.append(
            dict(
                **meta,
                symbol=key[0],
                entry=key[1],
                category=category,
                original=weight(y, "profit", other),
                first=weight(x, "first", capital),
                extra=extra,
                delta=net + extra,
                qty0=y["initial"] if y else 0,
                qty1=x["initial"] if x else 0,
                topup=x["added"] if x else 0,
            )
        )
    return dict(
        **meta,
        **{k: amounts[k] for k in ["extra", "common", "new", "miss"]},
        total=fsum(amounts.values()),
    ), items


def winner_rows(events, legs, meta):
    rows = []
    for r in events:
        key = r["symbol"], r["entry"]
        t = legs.get(key)
        hit = bool(t)
        alive = hit and (not t["exit"] or t["exit"] > r["day50"])
        ready = alive and bool(t["add_day"]) and t["add_day"] <= r["day50"]
        rows.append(
            dict(
                **meta,
                symbol=key[0],
                entry=key[1],
                day50=r["day50"],
                hit=int(hit),
                alive=int(alive),
                improved=int(ready),
                exit=t["exit"] if t else "",
                initial=float(t["fraction0"]) if hit else 0,
                add_day=t["add_day"] if hit else "",
                cover=float(t["fraction1" if ready else "fraction0"]) if alive else 0,
                profit=float(t["profit"]) if hit else 0,
                extra=float(t["extra"]) if hit else 0,
            )
        )
    return rows


def comparative(run):
    meta = json.loads((run / "design.json").read_bytes())
    checks = read(run / "audit/checks.csv")
    trade_data = read(run / "audit/trades.csv")
    trades = defaultdict(dict)
    for t in trade_data:
        trades[t["mode"], t["case"]][t["symbol"], t["entry"]] = t
    events = [
        r
        for r in read(REF / "tw_v1/events.csv")
        if r["status"] == "CLOSED" and float(r["peak_pct"]) >= 50
    ]
    assert len(events) == 40 and sum(r["entry"] >= "2022" for r in events) == 16
    out = defaultdict(list)
    stats = {}
    matrices = {}
    for a in checks:
        tag, k = a["mode"], a["case"]
        book = run / "accounts" / tag / k
        curve = read(book / "equity_curve.csv")
        nav = np.array([INITIAL] + [float(z["equity"]) for z in curve])
        usage = np.array([float(z["market_value"]) for z in curve]) / nav[1:]
        days = [r["time"][:10] for r in curve]
        assert len(days) == 2417 and days[-1201] == "2021-12-31"
        rr = np.diff(nav) / nav[:-1]
        matrices[tag, k] = rr
        legs = trades[tag, k]
        orders = read(book / "orders.csv")
        trials = read(book / "refills.csv") if (book / "refills.csv").exists() else []
        meta_row = dict(mode=tag, case=k)
        marked = winner_rows(events, legs, meta_row)
        out["winners"].extend(marked)
        for yr in range(2017, 2027):
            indices = [j for j, d in enumerate(days) if d.startswith(str(yr))]
            i, j = indices[0], indices[-1] + 1
            out["annual"].append(dict(**meta_row, year=yr, ret=nav[j] / nav[i] - 1))
        for p, start in PERIODS.items():
            attr = dict(**meta_row, period=p)
            i = 0 if p == "all" else 1217
            metrics = performance(nav[i:], rr[i:])
            windows = rolling(days[i:], rr[i:])
            hits = sum(sh > 1 for _, sh in windows)
            t0 = [t for t in legs.values() if t["entry"] >= start]
            adds = [t for t in legs.values() if t["add_day"] >= start]
            parts = [t for t in t0 if int(t["partial"])]
            win = [t for t in marked if t["entry"] >= start]
            requests = [r for r in trials if r["day"] >= start]
            reasons = Counter(r["reason"] for r in requests)
            assert len(adds) == reasons["filled"]
            reject = sum(
                r["reason"] == "insufficient_cash" and r["time"][:10] >= start
                for r in orders
            )
            common = dict(
                **attr,
                **metrics,
                hits=hits,
                windows=len(windows),
                rate=hits / len(windows),
                usage=usage[i:].mean(),
                buys=len(t0),
                partial=len(parts),
                orders_rejected=reject,
                attempts=len(requests),
                filled=len(adds),
                episode=nav[days.index(LAST) + 1] / nav[days.index(FIRST) + 1] - 1,
            )
            stats[tag, k, p] = common
            out["metrics"].append(common)
            out["coverage"].append(
                dict(
                    **attr,
                    n=len(win),
                    hit=sum(r["hit"] for r in win),
                    alive=sum(r["alive"] for r in win),
                    improved=sum(r["improved"] for r in win),
                    avg=fsum(r["cover"] for r in win) / len(win),
                    profit=fsum(r["profit"] for r in win),
                    extra=fsum(r["extra"] for r in win),
                )
            )
            out["completion"].append(
                dict(
                    **attr,
                    partial=len(parts),
                    attempted=sum(int(t["attempts"]) > 0 for t in parts),
                    added=sum(bool(t["add_day"]) for t in parts),
                    partial_mean=np.mean([float(t["fraction0"]) for t in parts]),
                    final_mean=np.mean([float(t["fraction1"]) for t in parts]),
                    small=sum(float(t["fraction0"]) < 0.1 for t in parts),
                    small_added=sum(
                        float(t["fraction0"]) < 0.1 and bool(t["add_day"])
                        for t in parts
                    ),
                    attempts=len(requests),
                    **{
                        key: reasons[key]
                        for key in (
                            "cash",
                            "filled",
                            "ex",
                            "left_pool",
                            "no_quote",
                            "price",
                            "risk",
                        )
                    },
                )
            )
            if tag != "base":
                base = stats["base", k, p]
                bridge, items = attribution(
                    legs,
                    trades["base", k],
                    start,
                    p,
                    metrics["opening"],
                    base["opening"],
                    attr,
                )
                check(bridge["total"], metrics["total"] - base["total"])
                out["bridge"].append(bridge)
                out["detail"].extend(items)
                out["effect"].append(
                    dict(
                        **attr,
                        **{
                            f: metrics[f] - base[f]
                            for f in ("annual", "sharpe", "drawdown", "total")
                        },
                        delta_usage=usage[i:].mean() - base["usage"],
                    )
                )
    for (tag, k, _p), r in stats.items():
        r["passes"] = int(
            all(
                stats[tag, k, x]["rate"] >= 0.8 and stats[tag, k, x]["sharpe"] > 1
                for x in PERIODS
            )
            and stats[tag, k, "all"]["drawdown"] >= -0.25
        )
    for k in meta["pools"]:
        for p, i in (("all", 0), ("post", 1217)):
            if meta.get("stress"):
                pairs = [("base", "refill", "skip", "skip")]
                if k in "CDEF":
                    pairs.append(("base", "refill", "rank", "both"))
                for series in pairs:
                    labels = (
                        {"B-A": "refill", "C-A": "skip", "D-B": "skip_refill"}
                        if series[2] == "skip"
                        else {
                            "C-A": "rank",
                            "D-A": "both",
                            "D-C": "add_rank",
                            "D-B": "rank_add",
                            "interaction": "interaction",
                        }
                    )
                    x = np.column_stack([matrices[m, k][i:] for m in series])
                    for block in BLOCKS:
                        for r in interval(x, p, block):
                            tag = labels.get(r.pop("comparison"))
                            if tag:
                                out["paired"].append(dict(case=k, mode=tag, **r))
                continue
            x = np.column_stack(
                [matrices[m, k][i:] for m in ("base", "refill", "first", "ready")]
            )
            for block in BLOCKS:
                for r in interval(x, p, block):
                    tag = {"B-A": "refill", "C-A": "first", "D-A": "ready"}.get(
                        r.pop("comparison")
                    )
                    if tag:
                        check(
                            r["delta"],
                            stats[tag, k, p]["sharpe"] - stats["base", k, p]["sharpe"],
                        )
                        out["paired"].append(dict(case=k, mode=tag, **r))
    issues = [r for r in out["metrics"] if r["passes"]]
    print("Pass", len(issues))
    return out


if __name__ == "__main__":
    run = Path(sys.argv[1])
    assert __debug__ and run.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((run / "run.json").read_bytes())["references"]
    )
    tables = comparative(run)
    dest = run / "tables"
    dest.mkdir()
    for name, rows in tables.items():
        print(name, len(rows))
        write(dest / (name + ".csv"), rows)
    print("script", digest(Path(__file__)))
