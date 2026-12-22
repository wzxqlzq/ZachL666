"""Replay order permutations within a single morning while freezing the prior path."""

from collections import defaultdict
from math import floor
from settings import OUT, SRC, specs, plan, read, write
from market import test

g = "G111110"
winners = {
    (t["symbol"], t["entry"])
    for t in read(SRC / "events.csv")
    if t["exit"] and t["day50"]
}
detail = []
groups = []
differences = []
attribution = []
cohorts = []
summaries = {(r["key"], r["scheme"], r["period"]): r for r in read(OUT / "summary.csv")}


def order_size(q):
    return min(int(q[n]) for n in ("signal_cap", "fund_cap", "risk_cap"))


def morning(d, orders, held, cash, gate, ranked):
    active = set(held)
    admitted = []
    shares = {}
    blocked = set()
    demand = 0.0
    for q in sorted(
        orders, key=lambda t: (int(t["signal_rank"]) if ranked else 0, t["symbol"])
    ):
        s = q["symbol"]
        p = float(q["price"])
        shares[s] = 0
        if gate and test(d, s, active)["industry_flag"]:
            blocked.add(s)
            continue
        target = order_size(q)
        if not target:
            continue
        demand += target * p * 1.0005
        admitted.append(s)
        qty = min(target, 100 * floor(cash / (1.0005 * p) / 100))
        if qty:
            active.add(s)
            shares[s] = qty
            cash -= qty * p * 1.0005
    return shares, blocked, admitted, demand, cash


def concentration(rows, column):
    amounts = defaultdict(float)
    for t in rows:
        amounts[t["symbol"]] += float(t[column])
    z = sorted(((v, k) for k, v in amounts.items() if v > 0), reverse=True)
    denom = sum(v for v, k in z)
    return (
        z[0][1],
        z[0][0] / denom,
        sum(v for v, k in z[:3]) / denom,
        sum((v / denom) ** 2 for v, k in z),
    )


for k in specs:
    paths = {}
    for scheme in [g, *plan["extensions"]]:
        f = OUT / k / scheme
        first = defaultdict(list)
        rows = read(f / "orders.csv.gz")
        tr = read(f / "trades.csv.gz")
        paths[scheme] = {(r["symbol"], r["entry"]): r for r in tr}
        for t in rows:
            if t["layer"] == "1":
                first[t["date"]].append(t)
        infos = []
        for d, orders in first.items():
            held = {t["symbol"] for t in tr if t["entry"] < d < (t["exit"] or "9999")}
            cash = float(orders[0]["after_sales"])
            gate = "I" in scheme
            native = "Q" in scheme
            a, ba, admitted, need, left = morning(d, orders, held, cash, gate, native)
            assert a == {q["symbol"]: int(q["shares"]) for q in orders}
            assert ba == {q["symbol"] for q in orders if q["status"] == "industry"}
            assert abs(left - float(orders[-1]["after"])) < 0.001
            b, bb, other, need2, _ = morning(d, orders, held, cash, gate, not native)
            conflict = len(admitted) > 1 and need > cash + 1e-6
            changed = a != b
            difference = sum(
                abs(a[q["symbol"]] - b[q["symbol"]]) * float(q["price"]) for q in orders
            )
            shifted = sum(
                (b[q["symbol"]] - a[q["symbol"]]) * float(q["price"])
                for q in orders
                if (q["symbol"], d) in winners
            )
            row = dict(
                key=k,
                scheme=scheme,
                date=d,
                after_sales=cash,
                signals=len(orders),
                eligible=len(admitted),
                need=need,
                conflict=int(conflict),
                filled=int(any(a.values())),
                changed=int(changed),
                different_gate=int(ba != bb),
                changed_at_conflict=int(changed and conflict),
                gross_abs_change=difference,
                lost=sum(1 for s in a if a[s] and not b[s]),
                added=sum(1 for s in a if b[s] and not a[s]),
                winner_delta=shifted,
            )
            infos.append(row)
            if len(orders) > 1:
                detail.append(row)
            if changed:
                for q in orders:
                    s = q["symbol"]
                    if a[s] != b[s]:
                        differences.append(
                            dict(
                                key=k,
                                scheme=scheme,
                                date=d,
                                symbol=s,
                                signal=q["signal"],
                                rank=q["signal_rank"],
                                price=q["price"],
                                requested=order_size(q),
                                actual=a[s],
                                reversed=b[s],
                                gate_actual=int(s in ba),
                                gate_reversed=int(s in bb),
                                winner=int((s, d) in winners),
                            )
                        )
        for period, start in [("all", "2017"), ("post", "2022")]:
            part = [t for t in infos if t["date"] >= start]
            z = [t for t in tr if t["entry"] >= start]
            w = [t for t in z if (t["symbol"], t["entry"]) in winners]
            s = summaries[k, scheme, period]
            assert len(w) == int(s["captured"])
            assert abs(sum(float(t["pnl"]) for t in w) - float(s["winner_pnl"])) < 0.001
            result = dict(
                key=k,
                scheme=scheme,
                period=period,
                multi=sum(t["signals"] > 1 for t in part),
            )
            for field in (
                "conflict",
                "changed",
                "changed_at_conflict",
                "different_gate",
                "gross_abs_change",
                "lost",
                "added",
                "winner_delta",
            ):
                result[field] = sum(t[field] for t in part)
            for field in "first_fills first_cash first_partial gate_rejects add_fills add_cash add_partial captured w2 held50 miss_cash miss_gate winner_cost winner_pnl".split():
                result[field] = s[field]
            for cohort, col, stem in [
                (w, "pnl", "w"),
                (w, "amount", "fund"),
                (z, "pnl", "all"),
            ]:
                for n, v in zip(
                    ("top_symbol", "top1", "top3", "hhi"),
                    concentration(cohort, col),
                    strict=True,
                ):
                    result[stem + "_" + n] = v
            groups.append(result)
    for base, comp in [(g, s) for s in plan["extensions"]] + [
        (g + "_I", g + "_IQ"),
        (g + "_Q", g + "_IQ"),
    ]:
        for period, start in [("all", "2017"), ("post", "2022")]:
            a, b = paths[base], paths[comp]
            common = {i for i in a.keys() & b.keys() if i[1] >= start}
            removed = {i for i in a.keys() - b.keys() if i[1] >= start}
            gained = {i for i in b.keys() - a.keys() if i[1] >= start}

            def net(m, ids):
                return sum(float(m[i]["pnl"]) for i in sorted(ids))

            for kind, univ in [("all", common | removed | gained), ("W4", winners)]:
                c = common & univ
                lost = removed & univ
                added = gained & univ
                delta = net(b, c) - net(a, c) + net(b, added) - net(a, lost)
                attribution.append(
                    dict(
                        key=k,
                        period=period,
                        base=base,
                        test=comp,
                        group=kind,
                        common=len(c),
                        lost=len(lost),
                        gained=len(added),
                        common_delta=net(b, c) - net(a, c),
                        lost_pnl=net(a, lost),
                        gained_pnl=net(b, added),
                        delta=delta,
                    )
                )
                if period == "all" or kind == "W4":
                    col = "profit" if kind == "all" else "winner_pnl"
                    assert (
                        abs(
                            delta
                            - (
                                float(summaries[k, comp, period][col])
                                - float(summaries[k, base, period][col])
                            )
                        )
                        < 0.001
                    )
                if period == "all" and kind == "W4":
                    for i in sorted(lost | added):
                        cohorts.append(
                            dict(
                                key=k,
                                base=base,
                                test=comp,
                                symbol=i[0],
                                entry=i[1],
                                change="lost" if i in lost else "gained",
                                amount=(a.get(i) or b[i])["amount"],
                                pnl=(a.get(i) or b[i])["pnl"],
                            )
                        )
for file, records in [
    ("competition", groups),
    ("multi_open", detail),
    ("reordered", differences),
    ("attribution", attribution),
    ("winner_swaps", cohorts),
]:
    write(OUT / (file + ".csv"), records)
    print(file, len(records))
