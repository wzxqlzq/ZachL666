"""Contribution by holding, purchase and interval, with carried-in shares marked at the boundary."""

from collections import Counter, defaultdict
from math import fsum

import numpy as np
from common import args, close, read, save
from metrics import perf


def main():
    out = args().run
    tags = ["base", "refill"]
    records = {t: read(out / "accounts" / t / "equity_curve.csv") for t in tags}
    days = ["2016-12-30"] + [r["time"][:10] for r in records["base"]]
    curves = {
        t: np.array([1e7] + [float(r["equity"]) for r in records[t]]) for t in tags
    }
    trades = {t: {} for t in tags}
    for p in read(out / "positions.csv"):
        trades[p["account"]][p["symbol"], p["entry"]] = p
    marks = {
        (p["account"], p["day"], p["symbol"], p["entry"]): (
            float(p["first"]),
            float(p["add"]),
        )
        for p in read(out / "marks.csv")
    }

    def asof(t, day, key):
        p = trades[t].get(key)
        if not p or p["entry"] > day:
            return 0.0, 0.0
        if p["exit"] and p["exit"] <= day:
            return float(p["first_pnl"]), float(p["add_pnl"])
        return marks[t, day, *key]

    tape = read(out / "execution.csv")
    rows = defaultdict(list)
    for a in read(out / "attempts.csv"):
        if int(a["filled"]) == 0:
            continue
        p = trades["refill"][a["symbol"], a["entry"]]
        risk = int(p["first"]) * (float(p["price"]) - float(p["stop"])) + int(
            p["add"]
        ) * (float(p["add_price"]) - float(p["stop"]))
        assert risk <= float(p["budget"]) + 1e-6
        key = dict(date=a["day"], symbol=a["symbol"], shares=int(a["filled"]))
        rows["fills"].append(key)
        rows["additions"].append(
            dict(
                **key,
                name=p["name"],
                entry=p["entry"],
                signal=a["signal"],
                attempts=p["tries"],
                initial_requested=p["requested"],
                first=p["first"],
                target=a["requested"],
                risk_limit=a["risk_limit"],
                cash_limit=a["cash_limit"],
                reason=a["reason"],
                first_price=p["price"],
                open=a["open"],
                fill_price=a["price"],
                stop=p["stop"],
                amount=p["add_cost"],
                commission=a["fee"],
                cash_before=a["cash_before"],
                cash_after=a["cash_after"],
                risk=risk,
                budget=p["budget"],
                used_risk_pct=100 * risk / float(p["budget"]),
                peak_pct=p["peak"],
                exit=p["exit"],
                first_pnl=p["first_pnl"],
                add_pnl=p["add_pnl"],
                position_pnl=p["net"],
            )
        )
    rows["unfilled"] = [
        p for p in trades["refill"].values() if int(p["partial"]) and not int(p["add"])
    ]
    periods = [
        ("full", days[0], days[-1]),
        ("2022+", "2021-12-31", days[-1]),
        ("spring", "2019-04-08", "2020-03-27"),
        ("inclusive", "2019-04-04", "2020-03-27"),
    ]
    for t in tags:
        i = days.index("2019-04-08")
        v = curves[t][i : days.index("2020-03-27") + 1]
        trough = (v / np.maximum.accumulate(v)).argmin()
        peak = v[: trough + 1].argmax()
        if not any((u, w) == (days[i + peak], days[i + trough]) for _, u, w in periods):
            periods.append(("drawdown_" + t, days[i + peak], days[i + trough]))
    for period, start, end in periods:
        stats = {}
        i = days.index(start)
        j = days.index(end)
        for tag in tags:
            series = curves[tag][i : j + 1]
            seed = series[0]
            trough = (series / np.maximum.accumulate(series)).argmin()
            peak = series[: trough + 1].argmax()
            cohort = [p for p in trades[tag].values() if start < p["entry"] <= end]
            partial = [p for p in cohort if int(p["partial"])]
            additions = [p for p in trades[tag].values() if start < p["add_day"] <= end]
            orders = [
                o for o in tape if o["account"] == tag and start < o["day"] <= end
            ]
            buys = [o for o in orders if o["side"] == "BUY"]
            attempts = [o for o in orders if o["side"] == "ADD"]
            rejects = sum(o["reason"] == "insufficient_cash" for o in buys)
            assert len(cohort) == sum(int(o["filled"]) > 0 for o in buys)
            assert len(partial) == sum(o["reason"] == "cash_limited" for o in buys)
            assert len(additions) == sum(int(o["filled"]) > 0 for o in attempts)

            def total(arr, k):
                return fsum(float(t[k]) for t in arr)

            m = dict(
                period=period,
                account=tag,
                from_close=start,
                to_close=end,
                **perf(series),
                peak=days[i + peak],
                trough=days[i + trough],
                usage=total(records[tag][i:j], "usage_pct") / (j - i),
                new_orders=len(buys),
                cash_rejects=rejects,
                reject_pct=100 * rejects / len(buys) if buys else 0,
                buys=len(cohort),
                partial=len(partial),
                partial_pct=100 * len(partial) / len(cohort) if cohort else 0,
                attempts=len(attempts),
                additions=len(additions),
                added_amount=total(additions, "add_cost"),
                commissions=total(orders, "commission"),
                slippage=fsum(
                    float(o["price"])
                    * int(o["filled"])
                    * 0.0005
                    / (0.9995 if o["side"] == "SELL" else 1.0005)
                    for o in orders
                ),
            )
            stats[tag] = m
            rows["metrics"].append(m)
            if tag == "refill":
                for reason, n in sorted(Counter(o["reason"] for o in attempts).items()):
                    rows["reasons"].append(
                        dict(period=period, unit="order_day", reason=reason, count=n)
                    )
                if end == days[-1]:
                    for reason, n in sorted(
                        Counter(
                            (
                                p["last_failure"]
                                if p["outcome"] == "failed_attempts"
                                else p["outcome"]
                            )
                            for p in partial
                        ).items()
                    ):
                        rows["reasons"].append(
                            dict(
                                period=period,
                                unit="partial_entry_last_outcome",
                                reason=reason,
                                count=n,
                            )
                        )
            if end == days[-1]:
                done = [p for p in cohort if p["exit"]]
                for level in [30, 50, 100]:
                    wins = [p for p in done if float(p["peak"]) >= level - 1e-9]
                    rows["winners"].append(
                        dict(
                            period=period,
                            account=tag,
                            level=level,
                            closed=len(done),
                            trades=len(wins),
                            names=len({p["symbol"] for p in wins}),
                            partial=sum(int(p["partial"]) for p in wins),
                            added=sum(bool(p["add_day"]) for p in wins),
                            first_cost=total(wins, "first_cost"),
                            add_cost=total(wins, "add_cost"),
                            net=total(wins, "net"),
                            add_pnl=total(wins, "add_pnl"),
                            contrib=100 * total(wins, "net") / seed,
                        )
                    )
        matched = []
        for key in sorted(set(trades["base"]) | set(trades["refill"])):
            b = trades["base"].get(key)
            r = trades["refill"].get(key)
            p = b or r
            if p["entry"] > end or p["exit"] and p["exit"] <= start:
                continue
            if b and r:
                assert b["exit"] == r["exit"]
                close(float(b["peak"]), float(r["peak"]))
            x = dict(
                period=period,
                symbol=p["symbol"],
                name=p["name"],
                entry=p["entry"],
                exit=p["exit"],
                group="common" if b and r else "new" if r else "lost",
                carry_in=int(p["entry"] <= start),
                open_end=int(not p["exit"] or p["exit"] > end),
                add_day=r["add_day"] if r and r["add_day"] <= end else "",
            )
            for t in tags:
                first, extra = asof(t, end, key)
                prev, carry = asof(t, start, key)
                x[t + "_first"] = first - prev
                x[t + "_add"] = extra - carry
                x[t + "_pp"] = 100 * (first - prev + extra - carry) / stats[t]["start"]
            x["first_pp"] = (
                100 * x["refill_first"] / stats["refill"]["start"] - x["base_pp"]
            )
            x["add_pp"] = 100 * x["refill_add"] / stats["refill"]["start"]
            x["diff_pp"] = x["first_pp"] + x["add_pp"]
            matched.append(x)
        for t in tags:
            close(total(matched, t + "_pp"), stats[t]["cumulative"])
        rows["matched"] += sorted(matched, key=lambda r: -abs(r["diff_pp"]))
        z = {"period": period}
        for kind in ["common", "new", "lost"]:
            g = [x for x in matched if x["group"] == kind]
            z.update({kind: len(g), kind + "_first_pp": total(g, "first_pp")})
        z.update(
            first_pp=total(matched, "first_pp"),
            add_pp=total(matched, "add_pp"),
            add_pnl=total(matched, "refill_add"),
            first_pnl_diff=total(matched, "refill_first")
            - total(matched, "base_first"),
            diff_pp=total(matched, "diff_pp"),
            pnl_delta=stats["refill"]["pnl"] - stats["base"]["pnl"],
        )
        close(z["diff_pp"], stats["refill"]["cumulative"] - stats["base"]["cumulative"])
        close(z["pnl_delta"], z["first_pnl_diff"] + z["add_pnl"])
        rows["attribution"].append(z)
        print(
            period,
            *[
                round(z[k], 5)
                for k in ("first_pp", "add_pp", "diff_pp", "add_pnl", "pnl_delta")
            ],
        )
    for name, arr in rows.items():
        save(out / (name + ".csv"), arr)


if __name__ == "__main__":
    main()
