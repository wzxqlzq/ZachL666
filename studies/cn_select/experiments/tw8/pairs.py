"""Match holdings by security and entry day. Only use as-of fields to describe which names qualified."""

from bisect import bisect_right
from collections import Counter, defaultdict
from settings import OUT, read, specs, write
from outcomes import subset, stats


def get(name):
    return read(OUT / (name + ".csv"))


def identity(q):
    return q["symbol"], q["entry"]


def covers(q, r):
    return q["symbol"] == r["symbol"] and max(q["entry"], r["entry"]) < min(
        q["exit"] or "9999", r["exit"] or "9999"
    )


def map_fills(k, f):
    buys = [
        q
        for q in read(OUT / f / k / "orders.csv")
        if q["side"] == "BUY" and q["status"] in ("FILLED", "REJECTED")
    ]
    table = {(q["symbol"], q["time"][:10]): q for q in buys}
    assert len(buys) == len(table)
    assert {t for t, q in table.items() if q["status"] == "FILLED"} == set(books[k, f])
    for t, r in books[k, f].items():
        order = table[t]
        signal = order["signal_time"][:10]
        w = weeks[bisect_right(weeks, signal) - 1]
        p = panel[w, t[0]]
        assert t[0] in schedules[k, w] and p["asof"] < w <= signal < t[1]
        turn = float(p["prior60"]) < 0 and float(p["recent20"]) > 0
        multi = turn and int(p["wins20"]) >= 3
        assert multi == (p["rank_consistent"] == "1") and turn == (
            p["rank_turn20"] == "1"
        )
        r.update(
            signal=signal,
            week=w,
            asof=p["asof"],
            turn=int(turn),
            multi=int(multi),
            prior60=100 * float(p["prior60"]),
            recent20=100 * float(p["recent20"]),
            wins20=p["wins20"],
            weight=order["reason"] or "full",
            requested=order["requested"],
            filled=order["filled"],
        )
    return table


periods = ["2022+", "full", "2017-21"]
funds = ["finite", "unlimited"]
comparators = [k for k in specs if k != "TW8"]
schedules = {
    (q["key"], q["week"]): set(q["ordered"].split(",")) for q in get("base_weekly")
}
weeks = sorted({t[1] for t in schedules})
panel = {(r["week"], r["symbol"]): r for r in get("base_candidates")}
assert len(panel) == 510 * 30
books = defaultdict(dict)
for q in get("trades"):
    book = books[q["key"], q["fund"]]
    assert identity(q) not in book
    book[identity(q)] = q
orders, missed, splits, changes, detail, weekly, drop, all_trades, features = (
    [],
    [],
    [],
    [],
    [],
    [],
    [],
    [],
    [],
)
stress = sorted({r["omit"] for r in get("runs") if r["omit"]})
for key in specs:
    lookup = {f: map_fills(key, f) for f in funds}
    funded, free = [books[key, f] for f in funds]
    for t, r in free.items():
        if t in funded:
            label = "same"
            assert (
                r["exit"] == funded[t]["exit"]
                and r["peak_pct"] == funded[t]["peak_pct"]
            )
            later = ""
        else:
            refusal = lookup["finite"].get(t, {}).get("reason") == "insufficient_cash"
            overlap = [q for q in funded.values() if covers(r, q)]
            later = min(
                (q["entry"] for q in overlap if q["entry"] > r["entry"]), default=""
            )
            label = (
                ("later" if later else "never")
                if refusal and len(overlap) == int(bool(later))
                else "other"
            )
        r.update(funding=label, later=later)
    for t, r in funded.items():
        r.update(funding="same" if t in free else "funded_only", later="")
    for f in funds:
        data = list(books[key, f].values())
        all_trades.extend(data)
        for p in periods:
            group = subset(data, p)
            instructions = [
                q
                for (s, d), q in lookup[f].items()
                if p == "full" or ((d >= "2022") == (p == "2022+"))
            ]
            frequency = Counter(q["reason"] for q in instructions)
            assert len(group) == len(instructions) - frequency["insufficient_cash"]
            orders.append(
                dict(
                    key=key,
                    fund=f,
                    period=p,
                    orders=len(instructions),
                    filled=len(group),
                    full=frequency[""],
                    partial=frequency["cash_limited"],
                    refused=frequency["insufficient_cash"],
                )
            )
            for label in sorted({q["funding"] for q in data}):
                missed.append(
                    dict(
                        key=key,
                        fund=f,
                        period=p,
                        group=label,
                        **stats([q for q in group if q["funding"] == label]),
                    )
                )
            for label, signal in [
                ("confirmed", lambda q: q["multi"]),
                ("turn_only", lambda q: q["turn"] and not q["multi"]),
                ("others", lambda q: not q["turn"]),
            ]:
                features.append(
                    dict(
                        key=key,
                        fund=f,
                        period=p,
                        group=label,
                        **stats([q for q in group if signal(q)]),
                    )
                )
            for omit in stress:
                drop.append(
                    dict(
                        key=key,
                        fund=f,
                        period=p,
                        omit=omit,
                        **stats(
                            [q for q in group if q["symbol"] not in omit.split(",")]
                        ),
                    )
                )
for ref in comparators:
    for p in periods:
        wks = [d for d in weeks if p == "full" or ((d >= "2022") == (p == "2022+"))]
        slots = [len(schedules["TW8", w] - schedules[ref, w]) for w in wks]
        weekly.append(
            dict(
                ref=ref,
                period=p,
                weeks=len(wks),
                changed=sum(x > 0 for x in slots),
                added=sum(slots),
                shared=len(slots) * 10 - sum(slots),
                share=100 * sum(slots) / (10 * len(slots)),
            )
        )
    for f in funds:
        a, b = books["TW8", f], books[ref, f]
        bygroup = defaultdict(list)
        for t in sorted(set(a) | set(b)):
            group = "common" if t in a and t in b else ("new" if t in a else "lost")
            owner, other = ("TW8", ref) if t in a else (ref, "TW8")
            q = books[owner, f][t]
            opp = books[other, f]
            if group == "common":
                assert q["exit"] == b[t]["exit"] and q["peak_pct"] == b[t]["peak_pct"]
            overlap = (
                next((z["entry"] for z in opp.values() if covers(q, z)), "")
                if group != "common"
                else q["entry"]
            )
            reason = (
                "same"
                if group == "common"
                else (
                    "selected"
                    if q["symbol"] in schedules[other, q["week"]]
                    else "not_selected"
                )
            )
            line = dict(
                ref=ref,
                group=group,
                why=reason,
                overlap=overlap,
                peer_pnl=opp[t]["pnl"] if t in opp else "",
                **q,
            )
            detail.append(line)
            bygroup[group].append(line)
        for p in periods:
            for label in ["common", "new", "lost"]:
                cohort = subset(bygroup[label], p)
                changes.append(
                    dict(
                        ref=ref,
                        fund=f,
                        period=p,
                        group=label,
                        also_selected=sum(
                            q["why"] == "selected" and bool(q["exit"]) for q in cohort
                        ),
                        overlap=sum(
                            bool(q["overlap"]) and bool(q["exit"]) for q in cohort
                        ),
                        peer_pnl=sum(float(q["peer_pnl"]) for q in cohort if q["exit"])
                        if label == "common"
                        else "",
                        **stats(cohort),
                    )
                )
                if label == "common":
                    continue
                for reason in ["selected", "not_selected"]:
                    chosen = [q for q in cohort if q["why"] == reason]
                    splits.append(
                        dict(
                            ref=ref,
                            fund=f,
                            period=p,
                            group=label,
                            why=reason,
                            **stats(chosen),
                        )
                    )
for name, rows in [
    ("orders", orders),
    ("cash_matches", missed),
    ("pairs", changes),
    ("pair_rows", detail),
    ("direct", splits),
    ("weekly_overlap", weekly),
    ("delete_only", drop),
    ("annotated", all_trades),
    ("features", features),
]:
    write(name + ".csv", rows)
print("Paired all entries", len(all_trades), "across three comparators.")
