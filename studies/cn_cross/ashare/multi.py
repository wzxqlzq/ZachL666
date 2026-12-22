"""Six locked portfolios. Validate both execution versions before looking at other paths."""

from functools import partial
import numpy as np
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.validation.metrics import performance
from .paired import (
    KEYS,
    ROOT,
    MECHANISMS,
    REFS,
    prepare,
    policy,
    Recorder,
    executions,
    config,
    compare_old,
    validate_pairs,
    write_json,
)
from .neighbours import PairedBook, terminal_schedule, audit
from . import trade_metrics, exposure_metrics, path_metrics
from .metric_screen import calculate, benchmarks

PINS = {
    "059": "d94557d12984715c6121fc087d00e376fa35514050b08534aab663585d8a6803",
    "060": "b86f0bf006e1cf27225c2d403414af2daec5e207e47a763a2aeea037fba165ae",
    "061": "317c70f41cca3592f89dbc1984bc76467dd8d070eb94ea816e6e0d45781cc9cf",
    "054": "616cc2a7ffcede564ff1ffcdd7dd338f12dbbe625112b07754591286b26cf77a",
    "058": "18e62372348670a21f7de1d5f3e608a062f9a1c3d8afa3b90391068220c2af1f",
}


def getbench(days):
    for num in ("059", "061"):
        assert seal(ROOT / num)[0] == PINS[num]
    series = benchmarks(ROOT / "059", days)
    rows = read(ROOT / "061/benchmark.csv")
    assert [t["day"] for t in rows] == days
    for k, tag in [("H00300", "total"), ("000300", "price")]:
        assert np.array_equal(series[k], [float(x[tag]) for x in rows])
    return series["H00300"], series["000300"]


def metrics(nav, days, total, price):
    r = np.diff(nav) / nav[:-1]
    s = performance(nav, r)
    downside = np.sqrt(np.mean(np.minimum(r, 0) ** 2) * 252)
    s.update(
        downside=downside,
        sortino=r.mean() * 252 / downside,
        omega=np.maximum(r, 0).sum() / (-np.minimum(r, 0).sum()),
    )
    s.update(path_metrics.summarize(nav, days))
    s.update(exposure_metrics.relative(r, total, days))
    s.update(
        {"price_" + k: v for k, v in exposure_metrics.relative(r, price, days).items()}
    )
    for col, x in calculate(r, total).items():
        assert abs(x - s[col]) < 1e-9, col
    # Independent sample regression and downside checks
    beta, intercept = np.linalg.lstsq(
        np.column_stack([total, np.ones(len(r))]), r, rcond=None
    )[0]
    assert abs(beta - s["beta"]) < 1e-10 and abs(intercept * 252 - s["alpha"]) < 1e-10
    assert abs(s["mdd"] + s["drawdown"]) < 1e-10
    assert abs(s["omega"] - 1 - r.sum() / (-r[r < 0].sum())) < 1e-10
    for year in (2022, 2025):
        a = next(i for i, d in enumerate(days) if d >= str(year))
        block = performance(nav[a:], r[a:])
        s.update(
            {str(year) + "_" + k: block[k] for k in ("annual", "sharpe", "drawdown")}
        )
    s["eligible"] = int(s["mdd"] <= 0.30 + 1e-12)
    return s


def assess(k, m, b, days, total, price, details=None, exits=True):
    nav = np.array([INITIAL] + [x["nav"] for x in b.daily])
    s = dict(strategy=k, case=m, **metrics(nav, days, total, price))
    s.update(trade_metrics.summarize(b, details))
    s.update(exposure_metrics.summarize(b, total, days))
    if exits:
        s.update(path_metrics.exit_summary(b))
    assert abs(s["closed_net"] + s["open_net"] - (nav[-1] - INITIAL)) < 1e-5
    return s, nav


def main(args):
    root = args.root
    for num, sig in PINS.items():
        assert seal(ROOT / num)[0] == sig
    h, v, cal, signal, prices = prepare(args, multi=True)
    days = list(v.days[120:])
    total, price = getbench(days)
    schedule = terminal_schedule(args, h)
    sink = Recorder(root)
    recorded = []
    summary = []
    trades = []
    check = {
        (row["strategy"], row["case"]): row
        for row in read(ROOT / "058/measures.csv")
        if row["variant"] == "main"
    }
    with np.load(ROOT / "054/curves.npz") as old:
        for k in KEYS:
            for m, engine in executions(args.market).items():
                b = PairedBook(
                    h,
                    v,
                    policy(k),
                    v.pools[REFS["B"]],
                    signal,
                    prices,
                    engine,
                    schedule=schedule,
                ).run(cal)
                assert not b.frozen and not b.conversions
                recorded.append(compare_old(args.archive, k, m, b))
                sink.add(b, k, m, "main", reconcile=partial(audit, schedule=schedule))
                detail = []
                s, nav = assess(k, m, b, days, total, price, detail)
                assert np.array_equal(nav[1:], old[k + "__" + m + "__main"])
                assert s["roll_n"] == 84
                for col in [
                    "annual",
                    "sharpe",
                    "drawdown",
                    "vol",
                    "mar",
                    "peak_to_back",
                    "underwater_max",
                    "mean_exposure",
                    "mean_effective",
                ]:
                    assert abs(s[col] - float(check[k, m][col])) < 1e-9, (k, m, col)
                assert abs(s["cvar95"] + float(check[k, m]["worst_5pct_mean"])) < 1e-10
                summary.append(s)
                trades.extend(dict(strategy=k, case=m, **x) for x in detail)
    assert validate_pairs([dict(x, variant="main") for x in summary]) == {"main"}
    write(root / "summary.csv", summary)
    write(root / "trades.csv", trades)
    write(root / "recomputed.csv", recorded)
    write_json(root / "days.json", days)
    write_json(
        root / "settings_multi.json",
        dict(pins=PINS, bench="H00300", price="000300", mechanisms=MECHANISMS),
    )
    sink.save(["main"])
    print("reconciled", len(summary), len(trades))


if __name__ == "__main__":
    main(config())
