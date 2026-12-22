"""Independently check prior-day inventory, net cash and every positive T cycle."""

from collections import defaultdict
from datetime import time
from .audit import check, FEES
from ..strategies.shares import lots_for
from ..strategies.positive import FUNDS


def verify_positive(e):
    raw = e.calculate_result()
    gross = (
        {} if raw is None else {str(r["date"]): r["total_pnl"] for r in raw.to_dicts()}
    )
    flows = defaultdict(list)
    for f in e.fills:
        flows[f["day"]].append(f)
    check(
        len(e.get_all_trades())
        == len(e.fills)
        == sum(v["status"] == "filled" for v in e.tickets.values()),
        "fills",
    )
    check(all(v["ended"] is not None for v in e.tickets.values()), "dangling")
    check(
        [x["day"] for x in e.ledger] == [d for d in e.sessions if d >= e.start_day],
        "calendar",
    )
    seed = e.capital * FUNDS.get(e.rule.fund, 0)
    cash = nav = e.capital
    pos = initial = div_buys = cycles = 0
    pending = None
    surplus = 0.0
    error = 0.0
    min_cash = cash
    temporary = e.rule.fund == "pulse"
    expiry = None
    for i, r in enumerate(e.ledger):
        day = r["day"]
        s = e.sessions[day]
        sellable = pos
        cash_div = round(pos * s.dividend, 2)
        check(cash_div == r["dividend"], "entitlement")
        if (
            temporary
            and not pending
            and expiry is not None
            and (
                i >= expiry
                or e.auction
                and any(k.startswith("divReturn") for k in e.signals.get(day, ()))
            )
        ):
            expiry = None
            seed = surplus = 0.0
        if cash_div and temporary and not pending:
            seed = cash_div
            expiry = i + 5 + int(e.auction)
        if cash_div:
            if e.rule.fund == "div" and not seed:
                seed = cash_div
            elif pending:
                pending["earned"] += round(s.dividend * pending["n"], 2)
        cash += cash_div
        expenses = 0.0
        for f in flows[day]:
            key = f["leg"]
            t = e.tickets[f["order"]]
            n = int(f["shares"])
            px = f["price"]
            check(
                n % 100 == 0
                and n > 0
                and s.lower <= px <= s.upper
                and t["stamp"] <= f["stamp"]
                and t["tick"] < f["tick"]
                and n == t["shares"],
                "invalid order",
            )
            check(
                f["stamp"].time() == time(9, 30)
                if e.auction
                else time(10) < f["stamp"].time() <= time(14, 30),
                "hours",
            )
            expense = sum(f[z] for z in FEES)
            expenses += expense
            if f["side"] == "BUY":
                paid = px * n + expense
                check(px <= t["limit"] and paid <= t["reserve"] + 1e-6, "buy")
                if key == "core":
                    check(not initial, "repeat core")
                    initial = n
                elif key.startswith("div"):
                    div_buys += n
                else:
                    check(
                        not pending
                        and key == "add"
                        and n - 100 <= sellable
                        and t["reserve"] <= seed + surplus + 1e-5,
                        "budget",
                    )
                    pending = dict(
                        n=n, paid=paid, earned=0.0, date=day, stamp=f["stamp"], i=i
                    )
                pos += n
                cash -= paid
            else:
                check(
                    pending
                    and key == "old"
                    and n <= sellable
                    and n == pending["n"] - 100
                    and px >= t["limit"]
                    and t["stamp"] >= pending["stamp"],
                    "T+1",
                )
                proceeds = px * n - expense
                delta = proceeds + pending["earned"] - pending["paid"]
                q = e.rounds[cycles]
                check(
                    (e.auction or delta >= -1e-5)
                    and abs(delta - q["surplus"]) < 1e-5
                    and q["duration"] == i - pending["i"]
                    and q["sell"] == day,
                    "cycle",
                )
                surplus += delta
                if temporary:
                    seed = surplus = 0.0
                    expiry = None
                pos -= n
                sellable -= n
                cash += proceeds
                cycles += 1
                pending = None
            min_cash = min(min_cash, cash)
            check(
                cash >= -1e-5 and pos == f["position"] and abs(cash - f["cash"]) < 1e-4,
                "balance",
            )
        floating = pending["n"] if pending else 0
        pot = seed + surplus + (pending["earned"] - pending["paid"] if pending else 0)
        check(
            pos == r["shares"] == initial + div_buys + 100 * cycles + floating
            and floating == r["open_qty"]
            and cycles == r["cycles"],
            "stock identity",
        )
        check(abs(pot - r["pot"]) < 1e-4 and pot >= -1e-4 and pot <= cash + 1e-4, "pot")
        nav += cash_div + gross.get(day, 0) - expenses
        error = max(
            error,
            abs(cash - r["cash"]),
            abs(nav - r["nav"]),
            abs(nav - cash - pos * s.close),
        )
        check(error < 1e-4, "nav")

        def fee(q, p, d=day):
            return e.rules.costs(
                e.vt, d, "BUY", q, p, commission=e.zero_slip_commission, minimum=5.0
            )["total"]

        extra = lots_for(r["cash"], s.close, fee)
        r.update(
            initial=initial,
            div_buys=div_buys,
            kept=100 * cycles,
            extra=extra,
            equiv=pos + extra,
            open_days=i - pending["i"] if pending else 0,
            open_pnl=round(floating * s.close - r["open_cash"] + r["open_div"], 2),
        )
    check(len(e.rounds) == cycles and initial > 0, "counts")
    return dict(
        sessions=len(e.ledger),
        fills=len(e.fills),
        orders=len(e.tickets),
        sales=cycles,
        max_error=error,
        min_cash=min_cash,
    )
