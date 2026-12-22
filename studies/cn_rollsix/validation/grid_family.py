"""Aggregate daily exposure/marking/fee identities separately from the policy."""

from collections import defaultdict
from .audit import check, FEES
from ..strategies.shares import lots_for
from ..strategies.engine import auction_cap


def audit(e):
    gross = {str(x["date"]): x["total_pnl"] for x in e.calculate_result().to_dicts()}
    check(e.started and len(e.ledger) == len(e.sessions), "incomplete")
    check(
        len(e.fills)
        == len(e.trades)
        == sum(v["status"] == "filled" for v in e.tickets.values()),
        "fill count",
    )
    check(all(v["ended"] for v in e.tickets.values()), "resting order")
    daily = defaultdict(list)
    for f in e.fills:
        daily[f["day"]].append(f)
    cash = nav = e.capital
    pos = prev = worst = holding = execution = fees = dividend = core = payout = net = 0
    for day, r in zip(e.sessions, e.ledger, strict=True):
        s = e.sessions[day]
        check(
            r["day"] == day and r["dividend"] == round(pos * s.dividend, 2),
            "calendar and dividend",
        )
        cash += r["dividend"]
        dividend += r["dividend"]
        holding += pos * (s.close - prev)
        nav += gross[day] + r["dividend"]
        settled = pos
        opening_cash = cash
        prev = s.close
        stamps = set()
        for f in daily[day]:
            n = int(f["shares"])
            t = e.tickets[f["order"]]
            px = f["price"]
            buy = f["side"] == "BUY"
            check(
                0 < n <= 1000000
                and n % 100 == 0
                and t["shares"] == n
                and s.lower <= px <= s.upper,
                "lots or limits",
            )
            check(t["tick"] < f["tick"] and t["stamp"] < f["stamp"], "order sequencing")
            if e.auction:
                check(
                    f["stamp"].strftime("%H%M") == "0930"
                    and (
                        t["limit"] == auction_cap(e.case, s) and px < s.upper
                        if buy
                        else px > s.lower
                    ),
                    "opening",
                )
            else:
                minute = f["stamp"].hour * 60 + f["stamp"].minute
                slot = (minute - 1) // 30
                check(
                    600 < minute <= 870
                    and slot not in stamps
                    and t["stamp"].minute in (0, 30),
                    "5m schedule",
                )
                stamps.add(slot)
            fee = sum(f[k] for k in FEES)
            real = e.rules.costs(
                e.vt, day, f["side"], n, px, commission=0.000084, minimum=5
            )["total"]
            check(not f["slippage"] and abs(fee - real) < 1e-6, "fee")
            if buy:
                check(
                    n * px + fee <= t["reserve"] + 1e-5 and px <= t["limit"], "reserve"
                )
                if e.auction:
                    opening_cash -= t["reserve"]
                    check(opening_cash >= -1e-5, "auction funds")
            else:
                settled -= n
                check(px >= t["limit"] and settled >= 0, "T+1")
            sign = 1 if buy else -1
            if f["action"] == "core":
                core += n
            elif f["action"] == "payout":
                payout += n
            else:
                net += sign * n
            pos += sign * n
            cash -= fee + sign * px * n
            nav -= fee
            fees += fee
            execution += sign * n * (s.close - px)
            check(
                pos == f["position"] and abs(cash - f["cash"]) < 1e-4 and cash >= -1e-6,
                "settled",
            )
        worst = max(
            worst,
            abs(nav - r["nav"]),
            abs(cash - r["cash"]),
            abs(nav - cash - pos * s.close),
            abs(nav - e.capital - holding - execution - dividend + fees),
        )
        check(
            worst < 1e-4
            and settled == r["old"]
            and pos == r["shares"] == core + payout + net,
            "daily identity",
        )
    eq = pos + lots_for(cash, prev, lambda n, p: e.fee_at(1, n, round(p * 100)))
    return dict(
        equiv=eq,
        core=core,
        reinvested=payout,
        net_shares=net,
        holding=round(holding, 2),
        execution=round(execution, 2),
        fees=round(fees, 2),
        dividend=round(dividend, 2),
        error=worst,
        fills=len(e.fills),
        orders=len(e.tickets),
    )


def reconcile_signal(ledger, tape):
    prev = 0
    for r in ledger:
        x = tape.get(r["day"], {})
        if not (x.get("core") or x.get("payout")):
            check(r["shares"] - prev == x.get("delta", 0), "signal tape")
        prev = r["shares"]
    return {
        b["day"]: tape[a["day"]]
        for a, b in zip(ledger, ledger[1:], strict=False)
        if a["day"] in tape and any(tape[a["day"]].values())
    }
