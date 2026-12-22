"""All percentage fields use percentage points. Entry cohorts and daily P&L kept separate."""

from collections import Counter, defaultdict
from math import fsum
from statistics import mean, median

import numpy as np
from common import close


def pc(x, y):
    return 100 * x / y if y else None


def avg(rows, col):
    return mean(float(t[col]) for t in rows) if rows else None


def med(rows, col):
    return median(float(t[col]) for t in rows) if rows else None


def tot(rows, col="pnl"):
    return fsum(float(t[col]) for t in rows)


def group(rows, key):
    r = defaultdict(list)
    for t in rows:
        r[key(t) if callable(key) else t[key]].append(t)
    return r


def perf(values):
    rets = np.diff(values) / values[:-1]
    n = len(rets)
    draw = values / np.maximum.accumulate(values) - 1
    sd = rets.std(ddof=1)
    return dict(
        days=n,
        start=values[0],
        end=values[-1],
        pnl=values[-1] - values[0],
        cumulative=100 * (values[-1] / values[0] - 1),
        annual=100 * ((values[-1] / values[0]) ** (252 / n) - 1),
        vol=sd * np.sqrt(252) * 100,
        sharpe=rets.mean() / sd * np.sqrt(252) if sd else 0,
        dd=100 * draw.min(),
    )


def roll(bp, p, series, days, out):
    rows = []
    for n in [252, 504, 756]:
        sub = []
        for end in range(n, len(series)):
            v = perf(series[end - n : end + 1])
            q = dict(
                bp=bp, period=p, window=n, first=days[end - n], last=days[end - 1], **v
            )
            sub.append(q)
            out.append(q)
        rows.append(
            dict(
                bp=bp,
                period=p,
                window=n,
                count=len(sub),
                positive=pc(sum(t["cumulative"] > 0 for t in sub), len(sub)),
                over1=pc(sum(t["sharpe"] > 1 for t in sub), len(sub)),
                median_ann=med(sub, "annual"),
                worst_ann=min(t["annual"] for t in sub),
                median_sr=med(sub, "sharpe"),
                p10_sr=np.quantile([t["sharpe"] for t in sub], 0.1),
                worst_sr=min(t["sharpe"] for t in sub),
                worst_dd=min(t["dd"] for t in sub),
                median_dd=med(sub, "dd"),
            )
        )
    return rows


def position(day):
    nz = [t for t in day if t["n"]]
    return dict(
        usage=avg(day, "usage"),
        over95=pc(sum(r["usage"] >= 95 for r in day), len(day)),
        positions=avg(day, "n"),
        max_positions=max(t["n"] for t in day),
        top1=avg(day, "top1"),
        top3=avg(day, "top3"),
        max_top1=max(t["top1"] for t in day),
        p95_top1=np.quantile([t["top1"] for t in day], 0.95),
        hhi=avg(nz, "hhi"),
        effective=avg(nz, "effective"),
    )


def execution(oo, cash, journey):
    c = Counter(t["state"] for t in oo)
    rejects = c["insufficient_cash"]
    partial = c["cash_limited"]
    fills = partial + c["full"]
    assert (
        len(oo)
        == fills + rejects + c["risk_below_lot"] + c["left_pool"] + c["end_of_backtest"]
    ), c
    valid = [
        t for t in oo if t["state"] in ["insufficient_cash", "cash_limited", "full"]
    ]
    closed = [t for t in cash if t["exit"]]
    weeks = group(valid, lambda t: (t["symbol"], t["week"]))
    rejweeks = [
        x for x in weeks.values() if any(t["state"] == "insufficient_cash" for t in x)
    ]
    cash_first = [t for t in journey if t["initial"] == "insufficient_cash"]
    return dict(
        orders=len(oo),
        fills=fills,
        full=c["full"],
        rejected=rejects,
        reject_rate=pc(rejects, len(oo)),
        reject_live=pc(rejects, len(valid)),
        partial=partial,
        partial_rate=pc(partial, fills),
        belowlot=c["risk_below_lot"],
        cancel=c["left_pool"],
        expired=c["end_of_backtest"],
        tiny=sum(0 < t["fill_ratio"] < 10 for t in oo),
        filled_value_pct=pc(
            tot(valid, "invested"),
            fsum(t["requested"] * t["open"] * 1.0005 for t in valid),
        ),
        cash_episodes=len(cash),
        ended=len(closed),
        later=sum(bool(t["later"]) for t in closed),
        missed=sum(not t["later"] for t in closed),
        unresolved=len(cash) - len(closed),
        unresolved_later=sum(bool(t["later"]) for t in cash if not t["exit"]),
        episodes=len(journey),
        initial_cash_rejected=len(cash_first),
        episode_rate=pc(len(cash_first), len(journey)),
        eligible_weeks=len(weeks),
        cash_weeks=len(rejweeks),
        entire_week_rejected=sum(not any(t["filled"] for t in x) for x in rejweeks),
    )


def tagged(bp, p, rr, initial, level):
    hits = [t for t in rr if t["peak_pct"] >= level - 1e-9]
    return dict(
        bp=bp,
        period=p,
        threshold=level,
        closed=len(rr),
        trades=len(hits),
        names=len(set(t["symbol"] for t in hits)),
        hit_rate=pc(len(hits), len(rr)),
        partial=sum(t["partial"] for t in hits),
        tiny=sum(t["fill_ratio"] < 10 for t in hits),
        net_hits=sum(t["net_pct"] >= level for t in hits),
        invested=tot(hits, "invested"),
        avg_weight=avg(hits, "weight_pct"),
        med_weight=med(hits, "weight_pct"),
        median_fill=med(hits, "fill_ratio"),
        plan_weight=avg(hits, "target_pct"),
        fraction=pc(
            tot(hits, "invested"),
            fsum(t["requested"] * (t["invested"] / t["shares"]) for t in hits),
        ),
        pnl=tot(hits),
        contrib=pc(tot(hits), initial),
        roc=pc(tot(hits), tot(hits, "invested")),
        net_mean=avg(hits, "net_pct"),
    )


def bridge(tr, split, stats):
    closed = [t for t in tr if t["entry"] >= split and t["exit"]]
    carried = [
        t for t in tr if t["entry"] < split and (not t["exit"] or t["exit"] >= split)
    ]
    opens = [t for t in tr if t["entry"] >= split and not t["exit"]]
    prev = tot(carried) - tot(carried, "prior")
    close(prev + tot(closed) + tot(opens), stats["pnl"])
    top = sorted(
        ((tot(g), s) for s, g in group(closed, "symbol").items()), reverse=True
    )
    return dict(
        closed=len(closed),
        open=len(opens),
        carry=len(carried),
        old_delta=prev,
        open_pnl=tot(opens),
        closed_pnl=tot(closed),
        win=pc(sum(t["pnl"] > 0 for t in closed), len(closed)),
        avg_net=avg(closed, "net_pct"),
        top_stock=top[0][1],
        top_pnl=top[0][0],
        top_pct=pc(top[0][0], stats["start"]),
        top3_pct=pc(fsum(z for z, s in top[:3]), stats["start"]),
        entry_weight=avg(closed + opens, "weight_pct"),
        median_entry=med(closed + opens, "weight_pct"),
    )


def paired(original, now, a, b):
    base = {(t["signal"], t["symbol"]): t for t in original}
    act = {(t["signal"], t["symbol"]): t for t in now}
    same = base.keys() & act.keys()
    added = [act[k] for k in act.keys() - same]
    lost = [base[k] for k in base.keys() - same]
    resize = pc(tot([act[k] for k in same]), b["start"]) - pc(
        tot([base[k] for k in same]), a["start"]
    )
    diff = b["cumulative"] - a["cumulative"]
    fresh = pc(tot(added), b["start"])
    gone = -pc(tot(lost), a["start"])
    other = pc(b["old_delta"] + b["open_pnl"], b["start"]) - pc(
        a["old_delta"] + a["open_pnl"], a["start"]
    )
    close(diff, resize + fresh + gone + other)
    return dict(
        bp=b["bp"],
        period=b["period"],
        same=len(same),
        added=len(added),
        lost=len(lost),
        resize_pp=resize,
        new_pp=fresh,
        lost_pp=gone,
        carry_pp=other,
        diff_pp=diff,
    )
