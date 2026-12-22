"""Peak return attribution by entry date, inclusive of buy day, exclusive of exit day."""

from statistics import mean, median
import numpy as np
import duckdb
from settings import DATA, read

levels = [30, 50, 100]

dates = [d["day"] for d in read(DATA / "CN_sessions.csv")]
di = {d: i for i, d in enumerate(dates)}
symbols = sorted({r["symbol"] for r in read(DATA / "CN_membership.csv")})
si = {s: i for i, s in enumerate(symbols)}
prices = np.full((len(symbols), len(dates)), np.nan)
with duckdb.connect(config={"threads": 1, "memory_limit": "100MB"}) as db:
    q = db.execute(
        """SELECT symbol,d,c FROM read_parquet(?)
                    WHERE d>=?::DATE AND quality='traded' AND v>0""",
        [str(DATA / "CN.parquet"), dates[0]],
    )
    while rows := q.fetchmany(15000):
        for s, d, c in rows:
            if s in si:
                prices[si[s], di[d.isoformat()]] = round(c, 2)
adjust = np.ones_like(prices)
for event in read(DATA / "cn_actions.csv"):
    if event["symbol"] in si and event["ex"] in di:
        adjust[si[event["symbol"]], di[event["ex"]]] *= float(event["multiplier"])
np.cumprod(adjust, axis=1, out=adjust)
prices /= adjust


def detail(row):
    s = row["symbol"]
    symbol = si[s]
    entry = row["entry_time"][:10]
    exit_day = row["exit_time"][:10]
    a, b = di[entry], di[exit_day] if exit_day else len(dates)
    assert (row["status"] == "CLOSED") == bool(exit_day)
    base = float(row["entry_price"]) / adjust[symbol, a]
    held = prices[symbol, a:b] / base
    assert np.isfinite(held[0])
    peak = int(np.nanargmax(held))
    result = dict(
        symbol=s,
        entry=entry,
        exit=exit_day,
        status=row["status"],
        sessions=b - a,
        peak_date=dates[a + peak],
        peak_pct=100 * (held[peak] - 1),
        net_pct=float(row["return_pct"]),
        pnl=float(row["net_pnl"]),
        reason=row["exit_reason"],
    )
    for p in levels:
        passed = np.nonzero(held >= 1 + p / 100 - 1e-11)[0]
        result[f"day{p}"] = dates[a + passed[0]] if passed.size else ""
    return result


def metrics(key, trades, period):
    active = [
        t
        for t in trades
        if period == "full" or ((period == "2017-21") == (t["entry"] < "2022-01-01"))
    ]
    closed = [t for t in active if t["status"] == "CLOSED"]
    n = len(closed)
    m = dict(
        selector=key,
        period=period,
        closed=n,
        open=len(active) - n,
        win_pct=100 * sum(t["pnl"] > 0 for t in closed) / n,
        mean_net_pct=mean(t["net_pct"] for t in closed),
        median_net_pct=median(t["net_pct"] for t in closed),
        losses=sum(t["pnl"] for t in closed if t["pnl"] < 0),
        profits=sum(t["pnl"] for t in closed if t["pnl"] > 0),
    )
    for p in levels:
        peaks = [t for t in closed if t[f"day{p}"]]
        nets = [t for t in closed if t["net_pct"] >= p]
        both = [t for t in peaks if t["net_pct"] >= p]
        assert all((t["peak_pct"] >= p - 1e-9) == bool(t[f"day{p}"]) for t in closed)
        m.update(
            {
                f"peak{p}": len(peaks),
                f"peak{p}_pct": 100 * len(peaks) / n,
                f"net{p}": len(nets),
                f"net{p}_pct": 100 * len(nets) / n,
                f"both{p}": len(both),
                f"loss_after{p}": sum(t["pnl"] < 0 for t in peaks),
                f"peak{p}_names": len({t["symbol"] for t in peaks}),
                f"open_peak{p}": sum(
                    bool(t[f"day{p}"]) for t in active if t["status"] == "OPEN"
                ),
            }
        )
    return m
