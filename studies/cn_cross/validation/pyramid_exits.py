"""Revalue the exact C entries without moving the stop. No new orders or units."""

from collections import defaultdict
from math import fsum
from pathlib import Path
import sys
import json
from studies.manage import verify
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.validation.refill import Inputs, check, dividend, bonus


def value(v, k, legs, raise_stop):
    s = legs[0]["symbol"]
    raw = v.px[s]
    ix = v.ix
    a = ix[legs[0]["entry"]]
    bought = {ix[t["day"]]: t for t in legs}
    assert a in bought and len(bought) == len(legs)
    cash = hi = stop = floor = mark = pre = 0.0
    n = 0
    due = locked = reason = exit_day = ""
    for i in range(a, len(v.days)):
        day = v.days[i]
        if i > a and i in v.events[s]:
            event = v.events[s][i]
            assert float(event["rights"]) == 0
            cash += dividend(n, event)
            new = bonus(n, event)
            if new:
                locked = max(locked, event["listing"])
            n += new
            stop, hi, floor, mark = [
                round(x * float(event["multiplier"]), 10)
                for x in (stop, hi, floor, mark)
            ]
        if i in bought:
            buy = bought[i]
            assert not due
            n += int(buy["qty"])
            cash -= float(buy["amount"]) * 1.0005
            if i == a or raise_stop:
                stop = float(buy["stop"])
        if raw[i, 4]:
            if due and day >= locked:
                cash += n * float(raw[i, 0]) * 0.9995 * 0.9995
                exit_day = day
                break
            mark = float(raw[i, 3])
            hi = max(hi, float(raw[i, 1]))
            floor = max(floor, hi * 0.9)
            if not due:
                if mark <= stop:
                    reason = "fixed_stop"
                elif k in "ACE" and mark < v.levels(s, i)[1]:
                    reason = "breakdown"
                elif k in "BDF" and mark <= floor:
                    reason = "percent_trail"
                if reason:
                    due = day
        if day == "2021-12-31":
            pre = cash + n * mark
    amount = cash if exit_day else cash + n * mark
    if exit_day and exit_day <= "2021-12-31":
        pre = amount
    return exit_day, amount, amount - pre, reason if exit_day else ""


def run(out, data):
    assert __debug__ and out.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((out / "run.json").read_bytes())["references"]
    )
    v = Inputs(out, data)
    source = read(out / "audit/legs.csv")
    orders = defaultdict(list)
    for t in source:
        if t["mode"] == "C":
            orders[t["case"], t["symbol"], t["entry"]].append(t)
    detail = []
    summary = []
    metrics = {
        (r["mode"], r["case"], r["period"]): r for r in read(out / "tables/metrics.csv")
    }
    for (k, s, e), legs in orders.items():
        end, pnl, post, why = value(v, k, legs, True)
        assert (end, why) == (legs[0]["exit"], legs[0]["reason"]), (k, s, e, end, why)
        check(pnl, fsum(float(x["profit"]) for x in legs))
        check(post, fsum(float(x["post"]) for x in legs))
        alt, net, tail, alternate = value(v, k, legs, False)
        assert (alt or "9999") >= (end or "9999")
        if end == alt:
            check(pnl, net)
        else:
            assert len(legs) > 1 and why == "fixed_stop"
        detail.append(
            dict(
                case=k,
                symbol=s,
                entry=e,
                layers=len(legs),
                actual_exit=end,
                shadow_exit=alt,
                reason=why,
                alt_reason=alternate,
                pnl=pnl,
                shadow=net,
                change=pnl - net,
                post=post,
                tail=tail,
                post_change=post - tail,
                changed=int(end != alt),
                overlap=int(
                    any(
                        c == k and sym == s and end < d < (alt or "9999")
                        for c, sym, d in orders
                    )
                    if end != alt
                    else False
                ),
            )
        )
    for k in "ABCDEF":
        trades = [r for r in detail if r["case"] == k]
        moved = [r for r in trades if r["changed"]]
        for p in ["all", "post"]:

            def amount(m):
                r = metrics[m, k, p]
                return float(r["end"]) - float(r["opening"])

            actual = amount("C")
            check(actual, fsum(x["pnl" if p == "all" else "post"] for x in trades))
            shadow = fsum(x["shadow" if p == "all" else "tail"] for x in trades)
            other = amount("L")
            delta = [r["change" if p == "all" else "post_change"] for r in moved]
            check(fsum(delta), actual - shadow)
            summary.append(
                dict(
                    case=k,
                    period=p,
                    entries=len(trades),
                    earlier=len(moved),
                    overlap=sum(x["overlap"] for x in moved),
                    helped=sum(d > 1e-6 for d in delta),
                    hurt=sum(d < -1e-6 for d in delta),
                    actual=actual,
                    shadow=shadow,
                    original=other,
                    timing=actual - shadow,
                    rest=shadow - other,
                    total=actual - other,
                )
            )
    write(out / "tables/exit_trace.csv", detail)
    write(out / "tables/exit_summary.csv", summary)
    print(
        len(detail),
        sum(x["changed"] for x in detail),
        sum(x["overlap"] for x in detail),
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
