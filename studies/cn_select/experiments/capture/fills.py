"""Report cash constraints on event winners and reconcile realized trading P&L."""

from settings import OUT, specs, read, write
from math import isclose

events = read(OUT / "winner_matrix.csv")
cases = read(OUT / "actual.csv")
winners = read(OUT / "actual_winners.csv")
fills, money = [], []
for k in specs:
    for f in ["finite", "unlimited"]:
        path = OUT / f / k
        orders = {
            (o["symbol"], o["time"][:10]): o
            for o in read(path / "orders.csv")
            if o["side"] == "BUY" and o["status"] == "FILLED"
        }
        trades = {
            (o["symbol"], o["entry_time"][:10]): o for o in read(path / "trades.csv")
        }
        assert set(orders) == set(trades)
        for r in events:
            if r["key"] != k or r[f] != "exact":
                continue
            key = r["symbol"], r["entry"]
            o, t = orders[key], trades[key]
            assert int(o["filled"]) == int(t["entry_shares"])
            assert (int(o["filled"]) < int(o["requested"])) == (
                f == "finite" and r["partial"] == "1"
            )
            assert any(
                w["key"] == k
                and w["fund"] == f
                and (w["symbol"], w["entry"]) == key
                and w["exact"] == "1"
                and isclose(float(w["pnl"]), float(t["net_pnl"]))
                for w in winners
            )
            fills.append(
                dict(
                    key=k,
                    fund=f,
                    symbol=key[0],
                    entry=key[1],
                    requested=o["requested"],
                    filled=o["filled"],
                    fill_pct=100 * int(o["filled"]) / int(o["requested"]),
                    actual_net_pct=t["return_pct"],
                    actual_pnl=t["net_pnl"],
                )
            )
        for a in cases:
            if a["key"] != k or a["fund"] != f:
                continue

            def include(d, period=a["period"]):
                return period == "full" or d >= "2022"

            closed = [
                float(t["net_pnl"])
                for (_, d), t in trades.items()
                if include(d) and t["exit_time"]
            ]
            exact = [
                r
                for r in fills
                if r["key"] == k and r["fund"] == f and include(r["entry"])
            ]
            assert len(closed) == int(a["closed"]) and len(exact) == int(a["same"])
            assert sum(x < 0 for x in closed) == int(a["loss"])
            money.append(
                dict(
                    key=k,
                    fund=f,
                    period=a["period"],
                    closed=len(closed),
                    pnl=sum(closed),
                    losses=sum(x for x in closed if x < 0),
                    exact_wins=len(exact),
                    full_fills=sum(r["fill_pct"] == 100 for r in exact),
                    exact_pnl=sum(float(r["actual_pnl"]) for r in exact),
                )
            )
write("winner_fills.csv", fills)
write("closed_pnl.csv", money)
print("Matched winner quantities and realized P&L", len(fills), len(money))
