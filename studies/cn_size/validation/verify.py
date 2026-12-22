"""Audit exports using the original account files; check rolling metrics with scalar sums."""

import json
from collections import Counter, defaultdict
from math import fsum, prod, sqrt
from statistics import mean, median, stdev

from common import BP, account, args, close, read, save, sha


def window(rows, start, r):
    v = start
    peak = start
    draw = 0
    rates = []
    for t in rows:
        now = float(t["equity"])
        rates.append(now / v - 1)
        peak = max(peak, now)
        draw = min(draw, 100 * (now / peak - 1))
        v = now
    close(v, float(r["end"]))
    close(start, float(r["start"]))
    close(draw, float(r["dd"]))
    close(100 * ((v / start) ** (252 / len(rates)) - 1), float(r["annual"]))
    close(
        mean(rates) * sqrt(252) / stdev(rates) if stdev(rates) else 0,
        float(r["sharpe"]),
    )


def run():
    a = args()
    base = a.run
    table = {(int(t["bp"]), t["period"]): t for t in read(base / "metrics.csv")}
    results = []
    hits = read(base / "winners.csv")
    rolls = read(base / "rolling_summary.csv")
    samples = defaultdict(list)
    import csv

    with (base / "rolling.csv").open(encoding="utf-8-sig", newline="") as f:
        for t in csv.DictReader(f):
            samples[int(t["bp"]), t["period"], int(t["window"])].append(t)
    weekly = read(base / "weekly_volatility.csv")
    assert len(weekly) == 510
    assert all(
        t["asof"] < t["week"]
        and 0 < int(t["selected"]) <= 10
        and int(t["universe"]) <= 300
        for t in weekly
    )
    actual = read(base / "trades.csv")
    cohort = read(base / "cash_episodes.csv")
    ann = read(base / "annual.csv")
    assert len(ann) == 50 and len(table) == 10 and len(rolls) == 30 and len(hits) == 30
    tech = read(base / "technical.csv")
    first = json.loads((a.ref / "inputs.json").read_text())["source"]["strategies"][
        "turtle"
    ]
    for b in BP:
        acct = account(a, b)
        assert sha(acct / "selections.csv") == sha(a.ref / "selections.csv")
        assert json.loads((acct / "rules.json").read_text()) == dict(
            first, risk_per_trade=b / 1e4
        )
        equity = read(acct / "equity_curve.csv")
        oo = read(acct / "orders.csv")
        ledger = read(acct / "trades.csv")
        assert len(equity) == 2417
        trade = {(t["symbol"], t["entry_time"][:10]): t for t in ledger}
        match = [t for t in actual if int(t["bp"]) == b]
        assert len(match) == len(ledger)
        for t in match:
            orig = trade[t["symbol"], t["entry"]]
            close(
                float(t["invested"]),
                float(orig["entry_price"]) * int(orig["entry_shares"]),
            )
            close(float(t["pnl"]), float(orig["net_pnl"]))
            assert orig["exit_time"][:10] == t["exit"]
        if b == 100:
            for f in [
                "equity_curve.csv",
                "orders.csv",
                "trades.csv",
                "entitlements.csv",
                "signals.csv",
            ]:
                assert read(acct / f) == read(a.ref / f)
        c = [t for t in cohort if int(t["bp"]) == b]
        end = {}
        for t in c:
            assert t["entry"] >= end.get(t["symbol"], "")
            end[t["symbol"]] = t["exit"] or "9999"
            assert (not t["later"]) or t["entry"] < t["later"] < end[t["symbol"]]
        close(
            sum(int(t["rejects"]) for t in c),
            sum(t["reason"] == "insufficient_cash" for t in oo),
        )
        for period, cut in [("full", "2017"), ("2022+", "2022")]:
            r = table[b, period]
            daily = [t for t in equity if t["time"][:10] >= cut]
            seed = float(equity[-len(daily) - 1]["equity"]) if period != "full" else 1e7
            window(daily, seed, r)
            close(mean(float(t["usage_pct"]) for t in daily), float(r["usage"]))
            close(
                prod(
                    1 + float(t["cumulative"]) / 100
                    for t in ann
                    if int(t["bp"]) == b and t["year"] >= cut
                ),
                float(r["end"]) / seed,
            )
            close(
                sum(float(r[z]) for z in ("closed_pnl", "old_delta", "open_pnl")),
                float(r["pnl"]),
            )
            relevant = [t for t in oo if t["side"] == "BUY" and t["signal_time"] >= cut]
            counts = Counter(t["reason"] for t in relevant)
            assert (
                len(relevant) == int(r["orders"])
                and counts["insufficient_cash"] == int(r["rejected"])
                and counts["cash_limited"] == int(r["partial"])
            )
            closed = [t for t in match if t["entry"] >= cut and t["exit"]]
            for z in [t for t in hits if t["period"] == period and int(t["bp"]) == b]:
                g = [
                    t
                    for t in closed
                    if float(t["peak_pct"]) >= float(z["threshold"]) - 1e-9
                ]
                assert len(g) == int(z["trades"]) and len(
                    {t["symbol"] for t in g}
                ) == int(z["names"])
                close(
                    fsum(float(t["pnl"]) for t in g) * 100 / seed, float(z["contrib"])
                )
            checks = 0
            for k in [252, 504, 756]:
                w = samples[b, period, k]
                summ = next(
                    t
                    for t in rolls
                    if t["period"] == period
                    and int(t["bp"]) == b
                    and int(t["window"]) == k
                )
                assert len(w) == int(summ["count"]) == len(daily) - k + 1
                close(
                    sum(float(t["sharpe"]) > 1 for t in w) * 100 / len(w),
                    float(summ["over1"]),
                )
                for j in sorted(
                    set([0, len(w) // 2, len(w) - 1, *range(0, len(w), 83)])
                ):
                    window(
                        daily[j : j + k],
                        float(daily[j - 1]["equity"]) if j else seed,
                        w[j],
                    )
                    checks += 1
            results.append(
                dict(
                    bp=b,
                    period=period,
                    sessions=len(daily),
                    buys=len(relevant),
                    closed=len(closed),
                    windows_sampled=checks,
                    matched=True,
                )
            )
    for period in ["full", "2022+"]:
        eligible = [
            float(t["atr_pct"])
            for t in tech
            if period == "full" or t["signal"] >= "2022"
        ]
        for t in read(base / "atr_groups.csv"):
            if t["period"] == period and t["band"] == "all":
                close(
                    median([int(t["bp"]) / (2 * atr) for atr in eligible]),
                    float(t["med_target"]),
                )
    save(base / "verified.csv", results)
    print(
        "Verified 5 accounts, 10 periods, 30 threshold groups, 30 rolling groups;",
        sum(t["windows_sampled"] for t in results),
        "sampled windows.",
    )


if __name__ == "__main__":
    run()
