"""Rebuild every end-of-day balance from trade records and vn.py's own gross PnL."""

from collections import defaultdict
from datetime import time
from math import isclose

FEES = ("commission", "stamp_tax", "transfer", "slippage")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def audit(e):
    alpha = e.calculate_result()
    gross = (
        {}
        if alpha is None
        else {str(r["date"]): r["total_pnl"] for r in alpha.to_dicts()}
    )
    cash = nav = e.capital
    lots = {}
    trades = defaultdict(list)
    closed = []
    for f in e.fills:
        trades[f["day"]].append(f)
    check(
        len(e.get_all_trades())
        == len(e.fills)
        == sum(t["status"] == "filled" for t in e.tickets.values()),
        "Trade count",
    )
    check(all(t["ended"] is not None for t in e.tickets.values()), "Unresolved orders")
    check(
        [r["day"] for r in e.ledger] == [d for d in e.sessions if d >= e.start_day],
        "Incomplete ledger",
    )
    err = 0
    for row in e.ledger:
        day = row["day"]
        session = e.sessions[day]
        div = (
            0
            if e.pine
            else round(sum(x["shares"] for x in lots.values()) * session.dividend, 2)
        )
        check(div == row["dividend"], "Wrong dividend entitlement")
        cash += div
        for lot in lots.values():
            lot["dividend"] += (
                round(lot["shares"] * session.dividend, 2) if not e.pine else 0
            )
        costs = 0
        for f in trades[day]:
            order = e.tickets[f["order"]]
            n, p = f["shares"], f["price"]
            leg = f["leg"]
            check(
                order["tick"] < f["tick"] and order["stamp"] <= f["stamp"],
                "Retroactive fill",
            )
            check(
                order["status"] == "filled"
                and order["shares"] == n
                and n % 100 == 0
                and session.lower <= p <= session.upper,
                "Invalid order",
            )
            check(
                f["stamp"].time() == time(9, 30)
                if e.auction
                else time(10) < f["stamp"].time() <= time(14, 30),
                "Order outside session",
            )
            fee = sum(f[k] for k in FEES)
            costs += fee
            if f["side"] == "BUY":
                check(
                    leg not in lots
                    and p <= order["limit"]
                    and p * n + fee <= order["reserve"] + 1e-6,
                    "Buy",
                )
                lots[leg] = dict(
                    buy_day=day, entry=p, shares=n, entry_fee=fee, dividend=0
                )
                cash -= p * n + fee
            else:
                old = lots.pop(leg)
                check(
                    day > old["buy_day"] and n == old["shares"] and p >= order["limit"],
                    "Exit",
                )
                cash += p * n - fee
                pnl = n * (p - old["entry"]) + old["dividend"] - old["entry_fee"] - fee
                closed.append(
                    dict(
                        leg=leg,
                        **old,
                        sell_day=day,
                        exit=p,
                        exit_fee=fee,
                        net=round(pnl, 6),
                    )
                )
            check(cash >= -1e-5 and abs(cash - f["cash"]) < 1e-4, "Cash balance")
        pos = sum(x["shares"] for x in lots.values())
        check(pos == row["shares"] and "|".join(sorted(lots)) == row["legs"], "Holding")
        nav += gross.get(day, 0) + div - costs
        err = max(
            err, abs(row["nav"] - nav), abs(row["nav"] - cash - pos * session.close)
        )
        check(
            isclose(row["nav"], nav, abs_tol=0.0001, rel_tol=0) and err < 0.0001, "NAV"
        )
    return closed, dict(
        case=e.case,
        sessions=len(e.ledger),
        orders=len(e.tickets),
        fills=len(e.fills),
        t1_exits=len(closed),
        max_nav_error=err,
        min_cash=min([e.capital] + [f["cash"] for f in e.fills]),
    )
