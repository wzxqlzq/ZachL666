"""Check the ATR boundary exactly in units of 1e-10 yuan and reconcile the five observed size cuts."""

from common import args, close, history, read, save, setup
from exposure import Paths


def main():
    a = args()
    out = a.run
    cfg, m, _, plan = setup(a)
    h = history(a, cfg, m, plan)
    paths = Paths(h, plan)
    # Published bars have 2 decimals. Adjustments in the price history round to 10.
    obs = []
    for (s, d), t in sorted(paths.technical.items(), key=lambda v: v[0][::-1]):
        pct = t["atr_pct"]
        if pct > 1 + 1e-9:
            continue
        j = paths.idx[d]
        bars = []
        for k in range(j - 1, -1, -1):
            z = h.daily[s].data[k]
            if z[4] > 0:
                bars.append((k, z[1:4].tolist()))
                if len(bars) == 21:
                    break
        for k, bar in bars:
            for l in range(k + 1, j + 1):
                ev = paths.acts.get((s, l))
                if ev:
                    bar[:] = [round(v * ev.multiplier, 10) for v in bar]
            bar[:] = [int(round(v * 10**10)) for v in bar]
        total = sum(
            max(bar[0], y[2]) - min(bar[1], y[2])
            for (_, bar), (_, y) in zip(bars, bars[1:])
        )
        px = round(t["price"] * 10**10)
        close(pct, 5 * total / px)
        obs.append(
            dict(
                symbol=s,
                signal=d,
                atr_pct=pct,
                strict_int=int(total * 5 < px),
                equal_int=int(total * 5 == px),
                float_low=int(pct < 1),
            )
        )
    save(out / "threshold.csv", obs)
    for cut in ["2017", "2022"]:
        rows = [r for r in obs if r["signal"] >= cut]
        print(
            cut,
            {
                k: sum(r[k] for r in rows)
                for k in ["strict_int", "equal_int", "float_low"]
            },
        )
    rows = []
    trades = read(out / "accounts/cap50/trades.csv")
    dest = read(out / "destinations.csv")
    for r in read(out / "sources.csv"):
        t = next(
            t
            for t in trades
            if t["symbol"] == r["symbol"] and t["entry_time"][:10] == r["entry"]
        )
        assert (
            t["exit_time"]
            and t["shares"] == t["entry_shares"] == r["qty"]
            and float(t["rights_cost"]) == 0
        )
        extra = int(r["uncapped_same_cash"]) - int(r["qty"])
        buy = float(t["entry_price"]) * 1.0005
        sell = float(t["exit_price"]) * 0.9995 + float(t["dividends"]) / int(
            t["shares"]
        )
        close(extra * buy, float(r["cash_kept"]))
        direct = (buy - sell) * extra
        close(direct, -float(t["net_pnl"]) * extra / int(r["qty"]))
        used = sum(
            float(d["cash_used"])
            for d in dest
            if d["source_day"] == r["entry"] and d["source"] == r["symbol"]
        )
        close(used + float(r["balance"]), float(r["cash_kept"]))
        rows.append(
            dict(
                name=r["name"],
                symbol=r["symbol"],
                entry=r["entry"],
                exit=r["exit"],
                shares_less=extra,
                release=extra * buy,
                used=used,
                unused=float(r["balance"]),
                direct_change_yuan=direct,
            )
        )
    save(out / "marginal.csv", rows)
    for cut in ["2017", "2022"]:
        v = [x for x in rows if x["entry"] >= cut]
        print(
            cut,
            {
                k: sum(x[k] for x in v)
                for k in ["release", "used", "unused", "direct_change_yuan"]
            },
        )


if __name__ == "__main__":
    main()
