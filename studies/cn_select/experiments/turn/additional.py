"""Quantify the selection-to-fill process, short stops, and the original examples."""

from collections import Counter
from statistics import mean
from settings import OUT, specs, read, write
from trade_review import detail


def get(name):
    return read(OUT / (name + ".csv"))


def stress_rates():
    rows = []
    for s in ("restart", "pair", "overall"):
        table = (
            get("restart")
            if s == "restart"
            else [q for q in get("stress") if q["period"] == "post" and q["test"] == s]
        )
        for q in table:
            k = q["key"]
            folder = (
                (OUT / "restart" / k)
                if s == "restart"
                else (OUT / "exclude" / (k + "_" + s))
            )
            trades = read(folder / "trades.csv")
            nav = read(folder / "equity_curve.csv")
            assert (
                abs(
                    1e7
                    + sum(float(t["net_pnl"]) for t in trades)
                    - float(nav[-1]["equity"])
                )
                < 1.0e-4
            )
            group = [
                detail(t)
                for t in trades
                if t["entry_time"] >= "2022" and t["status"] == "CLOSED"
            ]
            row = dict(
                key=k,
                test=s,
                closed=len(group),
                ret=q["ret"],
                sharpe=q["sharpe"],
                dd=q["dd"],
            )
            for level in [30, 50, 100]:
                count = sum(bool(t[f"day{level}"]) for t in group)
                row[f"peak{level}"] = count
                row[f"peak{level}pct"] = 100 * count / len(group)
            rows.append(row)
    write("stress_hits.csv", rows)


def run():
    panel = {(q["week"], q["symbol"]): q for q in get("cases_candidates")}
    selected = get("cases_weekly")
    signals = get("signal_details")
    orders = get("buy_orders")
    out = []
    for k in specs:
        for period in ("post", "pre", "all"):

            def included(day, period=period):
                return (
                    period == "all" or (day >= "2022") == (period == "post")
                ) and bool(day)

            weeks = [q for q in selected if q["key"] == k and included(q["week"])]
            portfolio = [q for q in signals if q["key"] == k and included(q["entry"])]
            closed = [q for q in portfolio if q["exit"]]
            flagged = [
                panel[q["week"], s] for q in weeks for s in q["ordered"].split(",")
            ]
            total = sum(int(q["rank_turn20"]) == 1 for q in flagged)
            turn = [q for q in closed if q["state"] == "turn"]
            new = [q for q in turn if q["base_match"] == "False"]
            requests = [q for q in orders if q["key"] == k and included(q["decision"])]
            assert sum(q["status"] == "FILLED" for q in requests) == len(portfolio)
            early = [
                q
                for q in closed
                if q["reason"] == "fixed_stop" and int(q["sessions"]) <= 10
            ]
            out.append(
                dict(
                    key=k,
                    period=period,
                    weeks=len(weeks),
                    slots=len(flagged),
                    turn_slots=total,
                    pct_slots=100 * total / len(flagged),
                    avg_turn=total / len(weeks),
                    avg_quality=100 * mean(float(q["rate"]) for q in flagged),
                    lowturn_slots=sum(int(q["rank_lowturn"]) == 1 for q in flagged),
                    filled=len(portfolio),
                    limited=sum(q["limited"] == "True" for q in portfolio),
                    rejected=sum(q["reason"] == "insufficient_cash" for q in requests),
                    closed=len(closed),
                    turn_closed=len(turn),
                    turn_rate=100 * len(turn) / len(closed),
                    hit30=sum(bool(q["day30"]) for q in turn),
                    hit50=sum(bool(q["day50"]) for q in turn),
                    hit100=sum(bool(q["day100"]) for q in turn),
                    new=len(new),
                    new30=sum(bool(q["day30"]) for q in new),
                    new50=sum(bool(q["day50"]) for q in new),
                    new100=sum(bool(q["day100"]) for q in new),
                    early=len(early),
                    earlyrate=100 * len(early) / len(closed),
                    stoprate=100 * mean(q["reason"] == "fixed_stop" for q in closed),
                )
            )
    write("turn_fills.csv", out)
    split = []
    for k in specs:
        for per in ["pre", "post"]:
            rows = [
                q
                for q in signals
                if q["key"] == k
                and q["exit"]
                and (q["entry"] >= "2022") == (per == "post")
            ]
            for side in ("all", "turn", "other"):
                group = [
                    q
                    for q in rows
                    if side == "all" or (q["state"] == "turn") == (side == "turn")
                ]
                row = dict(key=k, period=per, side=side, n=len(group))
                for level in (30, 50, 100):
                    hits = [q for q in group if q[f"day{level}"]]
                    row[f"peak{level}"] = len(hits)
                    row[f"net{level}"] = sum(
                        float(q["net_pct"]) >= level for q in group
                    )
                    row[f"both{level}"] = sum(
                        float(q["net_pct"]) >= level for q in hits
                    )
                    row[f"loss{level}"] = sum(float(q["net_pct"]) < 0 for q in hits)
                split.append(row)
    write("realization.csv", split)
    hist = Counter(int(r["observed"]) for r in panel.values() if r["week"] >= "2022")
    print("2022+ historical breakout sample counts", sorted(hist.items()))
    stress_rates()


if __name__ == "__main__":
    run()
