"""Rebuild settled inventory, cash, trading sleeve and gross vn.py PnL."""

from collections import defaultdict
from .audit import FEES, check
from ..strategies.shares import lots_for


def audit(e):
    by = defaultdict(list)
    for f in e.fills:
        by[f["day"]].append(f)
    check(all(x["ended"] is not None for x in e.tickets.values()), "live order")
    check(
        len(e.fills)
        == len(e.trades)
        == sum(x["status"] == "filled" for x in e.tickets.values()),
        "orders",
    )
    check(list(e.sessions) == [r["day"] for r in e.ledger], "sessions")
    gross = {str(r["date"]): r["total_pnl"] for r in e.calculate_result().to_dicts()}
    cash = nav = e.capital
    pos = n = completed = 0
    pot = e.seed
    maxerr = 0
    for r in e.ledger:
        day = r["day"]
        s = e.sessions[day]
        free = pos
        div = round(pos * s.dividend, 2)
        check(div == r["dividend"], "dividend")
        cash += div
        pot += round(n * s.dividend, 2)
        nav += div + gross[day]
        for f in by[day]:
            t = e.tickets[f["order"]]
            px = f["price"]
            qty = int(f["shares"])
            fee = sum(f[k] for k in FEES)
            amt = px * qty
            check(
                not f["slippage"]
                and t["tick"] < f["tick"]
                and s.lower <= px <= s.upper
                and 0 < qty == t["shares"]
                and qty % 100 == 0,
                "order",
            )
            check(
                abs(
                    fee
                    - e.rules.costs(
                        e.vt, day, f["side"], qty, px, commission=0.000084, minimum=5.0
                    )["total"]
                )
                < 1e-5,
                "fees",
            )
            if e.auction:
                cap = (
                    s.upper
                    if e.case == "auction"
                    else min(s.upper, round(s.ref * 100) * 102 // 100 / 100)
                )
                check(
                    f["stamp"].strftime("%H%M") == "0930"
                    and (
                        t["limit"] == cap and px < s.upper
                        if f["side"] == "BUY"
                        else px > s.lower
                    ),
                    "auction",
                )
            nav -= fee
            if f["side"] == "BUY":
                check(px <= t["limit"] and amt + fee <= t["reserve"] + 1e-6, "reserve")
                cash -= amt + fee
                pos += qty
                if f["leg"] == "add":
                    check(
                        not n and free >= qty and t["reserve"] <= pot + 1e-5, "sleeve"
                    )
                    n = qty
                    pot -= amt + fee
            else:
                check(
                    f["leg"] == "old" and px >= t["limit"] and qty == n <= free, "T+1"
                )
                cycle = e.rounds[completed]
                if cycle["trigger"]:
                    check(cycle["bar"] <= cycle["trigger"] < f["stamp"], "future stop")
                check(cycle["bar"] < f["stamp"], "entry before exit")
                completed += 1
                n = 0
                cash += amt - fee
                pos -= qty
                free -= qty
                pot += amt - fee
            check(
                abs(cash - f["cash"]) < 1e-4
                and pos == f["position"]
                and -1e-4 <= pot <= cash + 1e-4,
                "fill ledger",
            )
        maxerr = max(
            maxerr,
            abs(r["pot"] - pot),
            abs(nav - r["nav"]),
            abs(nav - cash - pos * s.close),
            abs(cash - r["cash"]),
        )
        check(maxerr < 1e-4 and n == r["open_qty"] and pos == r["shares"], "daily")
    check(completed == len(e.rounds) and e.built, "counts")
    check(
        abs(
            pot
            - e.seed
            - sum(r["surplus"] for r in e.rounds)
            + r["open_cash"]
            - r["open_div"]
        )
        < 1e-4,
        "profits",
    )
    equiv = pos + lots_for(cash, s.close, e.fee_buy)
    return dict(max_error=maxerr, days=len(e.ledger), sold=completed, equiv=equiv)
