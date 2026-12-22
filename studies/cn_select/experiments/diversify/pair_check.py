"""Cross-check attribution directly from account order ledgers, dates and actual share costs."""

from collections import Counter, defaultdict
import json
from math import isclose
from itertools import product
from settings import OUT, SRC, read, specs, plan


def rows(n):
    return read(OUT / (n + ".csv"))


def same(x, y):
    assert isclose(float(x), float(y), abs_tol=0.0001, rel_tol=1e-10), (x, y)


def uid(t):
    return t["key"], t["arm"], t["fund"]


def event(t):
    return t["symbol"], t["entry"]


log = Counter()
ledger = {}
held = {}
all_orders = {}
for ref in product(specs, plan["groups"], plan["funds"]):
    k, arm, fund = ref
    folder = f"{fund}/{arm}/{k}/"
    orders = [r for r in rows(folder + "orders") if r["side"] == "BUY"]
    ledger[ref] = {
        (r["symbol"], r["time"][:10]): r
        for r in orders
        if r["status"] in ("FILLED", "REJECTED")
    }
    all_orders[ref] = {(r["symbol"], r["signal_time"][:10]): r for r in orders}
    held[ref] = {
        (r["symbol"], r["entry_time"][:10]): r for r in rows(folder + "trades")
    }


def outcome(ref, t):
    s, d = event(t)
    order = ledger[ref].get((s, d))
    if order:
        return {"insufficient_cash": "cash", "cash_limited": "partial", "": "full"}[
            order["reason"]
        ]
    if any(
        sym == s and a <= t["signal"] < (r["exit_time"][:10] or "9999")
        for (sym, a), r in held[ref].items()
    ):
        return "held"
    order = all_orders[ref].get((s, t["signal"]))
    if order:
        assert order["reason"] == "left_pool"
        return "left_pool"
    return "not_selected"


pairs = defaultdict(list)
for t in rows("pairs"):
    pair = tuple(t[c] for c in ("key", "base", "fund0", "test", "fund1"))
    pairs[pair].append(t)
    for j in ("base", "test"):
        ref = t["key"], t[j], t["fund0" if j == "base" else "fund1"]
        cause = outcome(ref, t)
        assert t[j + "_entry_status"] == cause and cause not in (
            "not_selected",
            "left_pool",
        )
        assert (event(t) in held[ref]) == (cause in ("partial", "full"))
        if event(t) in held[ref]:
            assert t[j + "_exit_reason"] == held[ref][event(t)]["exit_reason"]
        log["pair_sides"] += 1
for r in rows("switches"):
    z = [
        q
        for q in pairs[tuple(r[c] for c in ("key", "base", "fund0", "test", "fund1"))]
        if (r["period"] == "full" or q["entry"] >= "2022")
        and (r["cohort"] == "all" or int(q["winner"]))
    ]
    assert (
        int(r["lost"])
        == int(r["cash_lost"]) + int(r["held_lost"])
        == sum(q["test_entry_status"] in ("held", "cash") for q in z)
    )
    assert (
        int(r["added"])
        == int(r["cash_added"]) + int(r["held_added"])
        == sum(q["base_entry_status"] in ("held", "cash") for q in z)
    )
    assert len(z) == sum(int(r[c]) for c in ("added", "lost", "same"))
    same(
        sum(float(q["test_pnl"] or 0) - float(q["base_pnl"] or 0) for q in z),
        float(r["same_pnl_delta"]) + float(r["added_pnl"]) - float(r["lost_pnl"]),
    )
    log["paired_totals"] += 1

winners = {event(r): r for r in read(SRC / "events.csv") if r["exit"] and r["day50"]}
for t in rows("winners"):
    assert outcome(uid(t), winners[event(t)]) == t["status"]
    log["winner_status"] += 1
origins = defaultdict(list)
for t in rows("add_fills"):
    assert t["scheme"] == "_".join((t["key"], t["fund"], t["arm"]))
    assert (t["day_fill"], t["stock"], t["layer"], t["shares"]) == (
        t["day"],
        t["symbol"],
        t["level"],
        t["filled"],
    )
    assert int(t["filled"]) > 0
    assert t["entry"] < t["day"] and t["day"] > t["signal"] >= t["entry"]
    assert int(t["outside"]) == int("0" in (t["signal_in"], t["open_in"]))
    assert t["arm"] == "CX" or t["outside"] == "0"
    ref = uid(t)
    order = ledger[ref][event(t)]
    assert t["requested"] == order["requested"]
    assert int(t["filled"]) <= int(t["requested"])
    assert t["fund"] == "finite" or t["requested"] == t["filled"]
    same(float(t["price"]) * int(t["filled"]), t["amount"])
    same(float(t["amount"]) * 0.0005, t["commission"])
    same(float(t["before"]) - float(t["amount"]) - float(t["commission"]), t["after"])
    origins[ref, event(t)].append(t)
    log["adds_verified"] += 1
for ref, book in held.items():
    for id_, r in book.items():
        f = ledger[ref][id_]
        adds = origins[ref, id_]
        assert [int(t["level"]) for t in adds] == list(range(2, 2 + len(adds))) and len(
            adds
        ) <= 3
        assert len({t["day"] for t in adds}) == len(adds)
        assert int(f["filled"]) + sum(int(t["filled"]) for t in adds) == int(
            r["entry_shares"]
        )
        same(
            float(f["fill_price"]) * int(f["filled"])
            + sum(float(t["amount"]) for t in adds),
            int(r["entry_shares"]) * float(r["entry_price"]),
        )
        log["lot_costs"] += 1
for r in rows("common"):
    ref = uid(r)
    tr = [
        t
        for ident, t in held[ref].items()
        if ident in winners and (r["period"] == "full" or ident[1] >= "2022")
    ]
    assert len(tr) == int(r["l1"])
    same(sum(float(t["entry_price"]) * int(t["entry_shares"]) for t in tr), r["amount"])
    same(sum(float(t["net_pnl"]) for t in tr), r["pnl"])
    for n in (2, 3, 4):
        assert sum(
            len(origins[ref, (q["symbol"], q["entry_time"][:10])]) >= n - 1 for q in tr
        ) == int(r[f"l{n}"])
    log["winner_totals"] += 1
print(dict(log))
(OUT / "pair_check.json").write_text(json.dumps(dict(log), indent=2))
