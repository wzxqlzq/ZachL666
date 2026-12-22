"""Regenerate account results and entry statistics under both funding assumptions."""

from settings import SRC, OUT, BASE, specs, read, write
from trade_review import dates, detail, metrics
import numpy as np

split = dates.index("2022-01-04")
cuts = {"2022+": (split, len(dates)), "full": (0, len(dates)), "2017-21": (0, split)}
ends = [
    i + 1
    for i, d in enumerate(dates)
    if i == len(dates) - 1 or dates[i + 1][:7] != d[:7]
]
years = sorted(set(d[:4] for d in dates))
market = read(SRC / "market.csv")
assert [m["day"] for m in market] == dates
state = np.array([m["market"] for m in market])
funds = ["finite", "unlimited"]
random_keys = [f"random{i:03d}" for i in range(1, 101)]
control = read(BASE / "CN_10_equity.csv")
assert [m["day"] for m in control] == dates
verification = {
    (int(q["selector"]), q["period"]): q for q in read(SRC / "verified_random_hits.csv")
}
archive = {(q["key"], q["period"]): q for q in read(SRC / "comparison.csv")}
records, windows, years_table, regimes, fills = [], [], [], [], []


def sharpe(r):
    return np.sqrt(252) * r.mean() / r.std(ddof=1) if r.std(ddof=1) else 0.0


def performance(r):
    eq = np.r_[1.0, (1 + r).cumprod()]
    return dict(
        ret=(eq[-1] - 1) * 100,
        annual=(eq[-1] ** (252 / len(r)) - 1) * 100,
        sharpe=sharpe(r),
        dd=100 * (eq / np.maximum.accumulate(eq) - 1).min(),
    )


def check(row, old, mapping):
    for k, v in mapping.items():
        assert np.isclose(row[k], float(old[v]), rtol=1e-9, atol=1e-8), (
            k,
            v,
            row[k],
            old[v],
        )


def evaluate(key, fund):
    folder = OUT / fund / key
    label = dict(key=key, fund=fund)
    if fund == "finite" and key in random_keys:
        num = int(key[-3:])
        raw = read(SRC / "replay" / f"{num}.csv")
        nav = np.array([1e7] + [float(x[str(num)]) for x in control])
        usage = cash = None
    else:
        raw = read(folder / "trades.csv")
        curve = read(folder / "equity_curve.csv")
        assert [x["time"][:10] for x in curve] == dates
        nav = np.array([1e7] + [float(x["equity"]) for x in curve])
        usage = np.array([float(x["usage_pct"]) for x in curve])
        cash = np.array([float(x["cash"]) for x in curve])
        np.testing.assert_allclose(
            usage,
            100 * np.array([float(x["market_value"]) for x in curve]) / nav[1:],
            atol=1e-8,
        )
        assert np.all(nav > 0)
    trades = [detail(x) for x in raw]
    assert np.isclose(
        1e7 + sum(q["pnl"] for q in trades), nav[-1], atol=0.001, rtol=1e-10
    )
    if key in specs:
        fills.extend(dict(**label, **t) for t in trades)
    daily = np.diff(nav) / nav[:-1]
    for period, (a, b) in cuts.items():
        m = metrics(key, trades, period)
        m.pop("selector")
        extra = dict(avg_usage="", max_usage="", debt_days="", over100="")
        if usage is not None:
            extra.update(
                avg_usage=usage[a:b].mean(),
                max_usage=usage[a:b].max(),
                debt_days=int((cash[a:b] < -1e-6).sum()),
                over100=int((usage[a:b] > 100 + 1e-8).sum()),
            )
        samples = []
        for j in ends:
            if a <= j - 756 and j <= b:
                s = sharpe(daily[j - 756 : j])
                samples.append(s)
                if key in specs:
                    windows.append(
                        dict(
                            **label,
                            period=period,
                            start=dates[j - 756],
                            end=dates[j - 1],
                            sharpe=s,
                        )
                    )
        hits = sum(v > 1 for v in samples)
        row = dict(
            **label,
            **m,
            start=dates[a],
            end=dates[b - 1],
            n=b - a,
            opening=nav[a],
            balance=nav[b],
            **performance(daily[a:b]),
            **extra,
            hits=hits,
            windows=len(samples),
            rate=100 * hits / len(samples),
            minimum=min(samples),
        )
        if fund == "finite":
            if key in specs:
                old = archive[
                    key, {"2022+": "post", "2017-21": "pre", "full": "all"}[period]
                ]
                check(
                    row,
                    old,
                    {
                        **{
                            k: k
                            for k in (
                                "ret",
                                "annual",
                                "sharpe",
                                "dd",
                                "avg_usage",
                                "balance",
                                "closed",
                                "open",
                                "peak30",
                                "peak50",
                                "peak100",
                                "net30",
                                "net50",
                                "net100",
                                "hits",
                                "windows",
                                "minimum",
                            )
                        },
                        "mean_net_pct": "mean_net",
                    },
                )
            else:
                check(
                    row,
                    verification[int(key[-3:]), period],
                    {k: k for k in m if k != "period"},
                )
        records.append(row)
    if key in specs:
        for yr in years:
            x = [i for i, d in enumerate(dates) if d.startswith(yr)]
            years_table.append(
                dict(
                    **label,
                    year=yr,
                    **performance(daily[x]),
                    avg_usage=usage[x].mean(),
                    debt_days=sum(cash[x] < -1e-6),
                )
            )
        for v in ("up", "flat", "down"):
            mask = state[split:] == v
            r = daily[split:][mask]
            regimes.append(
                dict(
                    **label,
                    state=v,
                    days=len(r),
                    linked=100 * ((1 + r).prod() - 1),
                    sharpe=sharpe(r),
                    avg_usage=usage[split:][mask].mean(),
                )
            )


def main():
    for k in [*specs, *random_keys]:
        for fund in funds:
            evaluate(k, fund)
    summary = []
    for p in cuts:
        for fund in funds:
            selected = [r for r in records if r["fund"] == fund and r["period"] == p]
            retained = [r for r in selected if r["key"] in specs]
            random = [r for r in selected if r["key"] in random_keys]
            assert len(random) == 100 and len(retained) == 16
            summary.extend(retained)
            med = {
                c: np.median([r[c] for r in random])
                if isinstance(x, (float, int, np.number))
                else x
                for c, x in random[0].items()
            }
            med.update(key="random")
            if fund == "finite":
                prior = archive[
                    "random", {"2022+": "post", "2017-21": "pre", "full": "all"}[p]
                ]
                check(
                    med,
                    prior,
                    {
                        "ret": "ret",
                        "sharpe": "sharpe",
                        "peak30_pct": "peak30pct",
                        "peak50_pct": "peak50pct",
                        "peak100_pct": "peak100pct",
                    },
                )
            summary.append(med)
    write("books.csv", records)
    write("summary.csv", summary)
    write("annual.csv", years_table)
    write("states.csv", regimes)
    write("rolling.csv", windows)
    write("trades.csv", fills)
    print(
        "Reconciled 232 accounts, 48 funded comparisons and 300 reference control cohorts.",
        flush=True,
    )


if __name__ == "__main__":
    main()
