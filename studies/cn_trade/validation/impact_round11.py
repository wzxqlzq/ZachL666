"""Lock each account's actual buys. Compare real exits with unraised stops on raw bars."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from math import fsum
from pathlib import Path
import sys

from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round11 import verify
from studies.cn_trade.validation.round1 import rows, save
from studies.cn_trade.validation.audit_round10 import Feed, amt, equal

CUT = date(2021, 12, 31)
ZERO = (0.0,) * 4


def split(lots, proceeds):
    qty = sum(x[0] for x in lots)
    return tuple(proceeds * q / qty - cost for q, cost in lots) + (0.0,) * (
        4 - len(lots)
    )


def track(feed, rule, p, first, adds, rights):
    """Track a fixed purchase schedule under the original exit and record both valuation dates."""
    symbol = p["symbol"]
    day = date.fromisoformat(p["entry"])
    actual_exit = date.fromisoformat(p["exit"]) if p["exit"] else None
    raw = feed.raw[symbol]
    basis = float(first["fill_price"])
    stop = float(first["stop"])
    q = int(first["filled"])
    lots = [(q, q * basis + float(first["commission"]))]
    plans = {date.fromisoformat(x["date"]): x for x in adds}
    assert len(plans) + 1 == int(p["layers"])
    high = trailing = div = 0.0
    raised_value = original_value = None
    prev = ZERO
    normal_exit = None
    lock = day
    signal = None
    hit = False
    mark = basis
    events = {a.ex: a for a in feed.events[symbol]}
    for i in range(feed.idx[day], len(feed.dates)):
        d = feed.dates[i]
        if d > day and d in events:
            a = events[d]
            assert day <= a.record
            sub, paid = rights.get((symbol, str(d)), (0, 0.0))
            if a.rights and actual_exit and d > actual_exit:
                # No new outlay after actual sale, including hypothetical rights.
                print("Later rights waived", p["case"], symbol, d)
                sub, paid = 0, 0.0
            if paid:
                prior = sum(x[0] for x in lots)
                lots = [(n, c + paid * n / prior) for n, c in lots]
            div += amt(q, a.cash)
            bonus = int(q * (Decimal(str(a.bonus)) + Decimal(str(a.transfer))))
            bonus += sub
            q += bonus
            if bonus and a.listing:
                lock = max(lock, a.listing)
            basis, stop, high, trailing, mark = [
                round(x * a.multiplier, 10) for x in (basis, stop, high, trailing, mark)
            ]
        if d in raw:
            op, hi, _, c, _ = raw[d]
            if d == actual_exit:
                assert d >= lock
                raised_value = split(lots, q * op * 0.9995**2 + div)
            if signal and d >= lock:
                normal_exit = d
                original_value = split(lots, q * op * 0.9995**2 + div)
                if d <= CUT:
                    prev = original_value
                break
            if d in plans:
                a = plans.pop(d)
                bought = int(a["shares"])
                lots.append(
                    (bought, bought * float(a["price"]) + float(a["commission"]))
                )
                q += bought
            mark = c
            high = max(high, hi)
            trailing = max(trailing, 0.9 * high)
            hit |= hi >= round(1.3 * basis, 10)
            if not signal and (
                c <= stop
                or (c < feed.levels(symbol, d)[1] if rule == "S0" else c <= trailing)
            ):
                signal = d
        if d == CUT:
            prev = split(lots, q * mark + div)
    if normal_exit is None:
        original_value = split(lots, q * mark + div)
    if not actual_exit:
        assert not normal_exit
        raised_value = original_value
    assert not plans and raised_value and original_value
    equal(fsum(raised_value), p["net"], 0.001)
    equal(sum(x[1] for x in lots), p["cost"], 0.001)
    changed = normal_exit != actual_exit
    if changed:
        assert (
            actual_exit
            and (not normal_exit or actual_exit < normal_exit)
            and p["raised_exit"] == "True"
        )
    else:
        assert raised_value == original_value
        assert hit == (p["peak30"] == "True")
    before = raised_value if actual_exit and actual_exit <= CUT else prev
    out = dict(
        case=p["case"],
        symbol=symbol,
        entry=day,
        exit=actual_exit,
        original_exit=normal_exit,
        layers=len(lots),
        earlier=int(changed),
        original_big=int(hit),
        actual_big=int(p["peak30"] == "True"),
        signal_nav=p["risk_base"],
        first_filled=p["first_filled"],
    )
    for tag, start, normal_start in (("all", ZERO, ZERO), ("post", before, prev)):
        actual = [x - y for x, y in zip(raised_value, start, strict=True)]
        normal = [x - y for x, y in zip(original_value, normal_start, strict=True)]
        for label, series in (("actual", actual), ("normal", normal)):
            for j, v in enumerate(series, 1):
                out[f"{tag}_{label}_{j}"] = v
        out[tag + "_timing"] = fsum(actual) - fsum(normal)
        out[tag + "_first_timing"] = actual[0] - normal[0]
        out[tag + "_add_net"] = fsum(actual[1:])
        out[tag + "_normal_add"] = fsum(normal[1:])
    return out


def decompose(case, base, tag, details, summary):
    def total(items, field):
        return fsum(x[tag + "_" + field] for x in items)

    def change(name):
        r = summary[name, tag]
        return float(r["closing"]) - float(r["opening"])

    data = details[case]
    earlier = [r for r in data if r["earlier"] and (tag == "all" or r["exit"] > CUT)]
    big = [r for r in earlier if r["original_big"]]
    gap = change(case) - change(base)
    layers = total(data, "add_net")
    delayed = total(data, "normal_add")
    first_time = total(data, "first_timing")
    timing = total(data, "timing")
    path = total(data, "normal_1") - total(details[base], "normal_1")
    equal(gap, layers + first_time + path, 0.01)
    equal(gap, delayed + timing + path, 0.01)
    # With monotone prices, at layer 3 both policies have exactly the same stop.
    # Only exits after the second fill and before a third fill can move on locked buys.
    second = [x for x in data if x["layers"] == 2]
    nav = float(summary[case, tag]["opening"])
    ref_nav = float(summary[base, tag]["opening"])
    path_return = (
        total(data, "normal_1") / nav - total(details[base], "normal_1") / ref_nav
    )
    delta_return = float(summary[case, tag]["total"]) - float(
        summary[base, tag]["total"]
    )
    equal((layers + first_time) / nav + path_return, delta_return, 1e-8)
    return dict(
        case=case,
        base=base,
        period=tag,
        pnl_change=gap,
        first_timing=first_time,
        add_actual=layers,
        other_path=path,
        add_original=delayed,
        whole_timing=timing,
        early_exits=len(earlier),
        improved=sum(x["all_timing"] > 0 for x in earlier),
        early_big=len(big),
        missed_big=sum(not x["actual_big"] for x in big),
        big_timing=total([x for x in data if x["original_big"]], "timing"),
        second_only_timing=total(second, "timing"),
        layer2=total(data, "actual_2"),
        layer3=total(data, "actual_3"),
        layer4=total(data, "actual_4"),
        delta_return=delta_return,
        add_return=layers / nav,
        first_timing_return=first_time / nav,
        path_return=path_return,
        original_add_return=delayed / nav,
        whole_timing_return=timing / nav,
        locked_change=layers + first_time,
        locked_return=(layers + first_time) / nav,
    )


def main(run, rule):
    verify(run)
    if rule == "S0":
        snap(run, "validation/impact_round11.py")
    assert (
        rule in ("S0", "F10")
        and (run / "source/validation/impact_round11.py").read_bytes()
        == Path(__file__).read_bytes()
    )
    h, _ = load(run)
    feed = Feed(h)
    ps = defaultdict(list)
    for p in rows(run / f"positions_{rule}.csv"):
        ps[p["case"]].append(p)
    fills = defaultdict(list)
    for x in rows(run / "add_fills.csv"):
        fills[x["case"], x["symbol"], x["entry"]].append(x)
    summary = {(r["case"], r["period"]): r for r in rows(run / "summary.csv")}
    details = defaultdict(list)
    for name, positions in ps.items():
        src = run / "accounts" / name
        firsts = {
            (o["symbol"], o["time"][:10]): o
            for o in rows(src / "orders.csv")
            if o["side"] == "BUY" and o["status"] == "FILLED"
        }
        rights = {
            (e["symbol"], e["ex"]): (int(e["shares_added"]), -float(e["cash_change"]))
            for e in rows(src / "entitlements.csv")
            if e["kind"] == "subscribe"
        }
        for p in positions:
            k = p["symbol"], p["entry"]
            x = track(feed, rule, p, firsts.pop(k), fills[(name, *k)], rights)
            details[name].append(x)
        assert not firsts
        for tag in ("all", "post"):
            r = summary[name, tag]
            pnl = fsum(
                x[tag + "_actual_1"] + x[tag + "_add_net"] for x in details[name]
            )
            equal(pnl, float(r["closing"]) - float(r["opening"]), 0.01)
        print(
            name,
            len(positions),
            "positions checked, actual and post-2021 P&L verified",
            flush=True,
        )
    effects = []
    delays = []
    for suffix in ("", "_U"):
        for tag in ("all", "post"):
            for g, ref in (("C", "Half"), ("D", "Quarter"), ("C3", "Half")):
                case = rule + "_" + g + suffix
                base = rule + "_" + ref + suffix
                effects.append(decompose(case, base, tag, details, summary))
            case = rule + "_C3" + suffix
            base = rule + "_C" + suffix
            alt = summary[case, tag]
            old = summary[base, tag]
            affected = [
                x
                for x in details[base]
                if x["layers"] == 2
                and x["earlier"]
                and (tag == "all" or x["exit"] > CUT)
            ]
            pnl = (
                float(alt["closing"])
                - float(alt["opening"])
                - float(old["closing"])
                + float(old["opening"])
            )
            locked = -effects[-3]["second_only_timing"]
            delays.append(
                dict(
                    case=case,
                    base=base,
                    period=tag,
                    delayed=len(affected),
                    big=sum(x["original_big"] for x in affected),
                    locked_gain=locked,
                    other_path=pnl - locked,
                    pnl_change=pnl,
                )
            )
    assert len(details) == 10
    save(run / f"lots_{rule}.csv", [x for data in details.values() for x in data])
    save(run / f"impact_{rule}.csv", effects)
    save(run / f"delay_{rule}.csv", delays)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
