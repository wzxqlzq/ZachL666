"""Independent check of financing, position limits, and per-fill exposure."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
import json, sys
from .audit import read
from ..experiments.market import rows, save


def check(run):
    info = json.loads((run / "summary.json").read_text())
    checks = {}
    for s in info["scenarios"]:
        group = s["name"]
        if group in ("legacy2", "equal"):
            continue
        p = run / group
        assert s["pyramid_atr"] == 1.0 and s["usd_monthly"]
        pnl = sum(float(x["pnl"]) for x in read(p / "attribution.csv"))
        assert abs(pnl - s["financing"] - s["end"] + s["capital"]) < 1e-5
        positions = Counter()
        targets = {}
        buys = []
        orders = read(p / "orders.csv")
        for o in orders:
            t = o["symbol"]
            assert positions[t] == int(o["units_before"]) and sum(
                positions.values()
            ) == int(o["market_before"])
            if positions[t]:
                assert abs(targets[t] - float(o["next_before"])) < 1e-6
            if o["side"] == "BUY":
                equity = float(o["before"]) - float(o["slippage"]) - float(o["fees"])
                exposure = 1 - float(o["cash"]) / equity
                assert exposure <= s["limit"] + 1e-8
                assert int(o["qty"]) == int(
                    float(o["before"]) * 0.01 / (2 * float(o["atr"]))
                )
                targets[t] = (
                    targets[t] if positions[t] else float(o["entry"])
                ) + float(o["atr"])
                positions[t] += 1
                assert positions[t] <= 4 and sum(positions.values()) <= 10
                buys.append(
                    dict(
                        time=o["time"],
                        symbol=t,
                        reason=o["reason"],
                        after_buy_exposure=exposure,
                        max_allowed=s["limit"],
                        equity=equity,
                        market_value=equity - float(o["cash"]),
                        layers=sum(positions.values()),
                    )
                )
            else:
                positions[t] = 0
        rows(p / "buy_check.csv", buys)
        daily = read(p / "daily.csv")
        # Calculate each calendar month's accumulated expense using a separate ledger.
        accrued = defaultdict(float)
        overnight = []
        for a, b in zip(daily, daily[1:]):
            d = date.fromisoformat(a["date"])
            cash = float(a["cash"])
            while d < date.fromisoformat(b["date"]):
                month = d.strftime("%Y-%m")
                loan = max(0.0, -cash - accrued[month])
                interest = loan * s["interest"] / 360
                accrued[month] += interest
                cash -= interest
                if loan > 1e-6:
                    overnight.append(
                        dict(date=d, debt=loan, interest=interest, month=month)
                    )
                d += timedelta(days=1)
        assert abs(sum(accrued.values()) - s["financing"]) < 1e-5
        if overnight:
            rows(p / "overnight.csv", overnight)
        bars = read(p / "equity_curve.csv")
        peak = max(bars, key=lambda a: float(a["exposure"]))
        counts = Counter(o["reason"] for o in orders)
        checks[group] = dict(
            **counts,
            peak_buy=max(x["after_buy_exposure"] for x in buys),
            hourly_peak=float(peak["exposure"]),
            peak_time=peak["time"],
            over_limit=sum(float(r["exposure"]) > s["limit"] + 1e-9 for r in bars),
            peak_stocks=max(
                sum(int(r[t]) > 0 for t in ["AAPL", "LLY", "NVDA", "TSLA"])
                for r in bars
            ),
            above_100=sum(float(r["exposure"]) > 1 for r in bars),
            bars=len(bars),
            nights=len(overnight),
            max_loan=max([0] + [x["debt"] for x in overnight]),
            interest=sum(accrued.values()),
            count_full=sum(int(t["layers"]) == 4 for t in read(p / "trades.csv")),
        )
    save(run / "margin_audit.json", checks)
    print("PASS", len(checks), "monthly-interest scenarios", checks["margin2"])


if __name__ == "__main__":
    check(Path(sys.argv[1]))
