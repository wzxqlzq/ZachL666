"""Run only offline, within a fresh directory created by studies/manage.py."""

import argparse, json, sys, shutil, hashlib, platform
from pathlib import Path
import exchange_calendars
from studies.manage import verify
from .market import START, END, SP, SYMS, BASE, save, rows, load, validate_feed
from .engine import Replay, stats
from .fees import fees


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--margin-study", action="store_true")
    args = parser.parse_args()
    data = args.data_dir.resolve()
    run = args.output_dir.resolve()
    root = BASE.parents[1] / "results" / "futu_turtle"
    assert run.parent == root and run.name.isdecimal()
    assert data == root / "reference" / "us_v1"
    record = json.loads((run / "run.json").read_text())
    assert record["study"] == "futu_turtle" and record["references"] == verify(
        "futu_turtle"
    )
    assert not (run / "code").exists()
    shutil.copytree(BASE, run / "code")
    digest = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()
    save(
        run / "code_sha256.json",
        {
            str(p.relative_to(run / "code")): digest(p)
            for p in (run / "code").rglob("*")
            if p.is_file()
        },
    )
    cfg = dict(
        capital=60000.0,
        slip=5.0,
        plan="fixed",
        limit=1.0,
        interest=0.048,
        delay=False,
        lag_daily=False,
        pyramid_atr=1.0,
    )
    scenarios = [
        dict(name=name, **(cfg | patch))
        for name, patch in [
            ("cash", {}),
            ("equal", {}),
            ("margin2", {"limit": 2.0}),
            ("no_slip", {"slip": 0.0}),
            ("stress10", {"slip": 10.0}),
            ("waiver", {"plan": "waiver"}),
            ("tiered", {"plan": "tiered"}),
            ("gross", {"plan": "free", "slip": 0.0}),
            ("lag_hour", {"delay": True}),
            ("lag_daily", {"lag_daily": True}),
            ("taf", {"plan": "taf"}),
            ("default05", {"pyramid_atr": 0.5}),
        ]
    ]
    if args.margin_study:
        cfg.update(limit=2.0, usd_monthly=True)
        scenarios = [
            dict(name=name, **(cfg | patch))
            for name, patch in [
                ("cash", {"limit": 1.0}),
                ("equal", {"limit": 1.0}),
                ("margin2", {}),
                ("legacy2", {"usd_monthly": False}),
                ("cap150", {"limit": 1.5}),
                ("cap180", {"limit": 1.8}),
                ("cap190", {"limit": 1.9}),
                ("cap195", {"limit": 1.95}),
                ("stress10", {"slip": 10.0}),
                ("rate6", {"interest": 0.06}),
                ("lag_hour", {"delay": True}),
                ("lag_daily", {"lag_daily": True}),
            ]
        ]
    save(
        run / "config.json",
        dict(
            symbols=SYMS,
            start=START,
            end=END,
            timezone="America/New_York",
            scenarios=scenarios,
            data=str(data),
            source=record["references"],
            python=platform.python_version(),
            calendar=exchange_calendars.__version__,
            invocation=sys.argv,
        ),
    )
    assert abs(sum(fees(END, 100, 20000, "BUY").values()) - 2.3) < 1e-9
    assert abs(sum(fees(END, 100, 20000, "SELL").values()) - 2.72) < 1e-9
    assert fees(END, 200, 20000, "BUY", "tiered", 400)["platform"] == 1.8
    market = load(data, run)
    checks = validate_feed(market, data, run)
    print("feed", checks, flush=True)
    summaries = []
    curves = {}
    for cfg in scenarios:
        summary, series = Replay(market, cfg, run / cfg["name"]).run()
        summaries.append(summary)
        curves[cfg["name"]] = [r["equity"] for r in series]
        print(
            summary["name"],
            *[
                round(summary[k], 5)
                for k in ["total", "annual", "mdd", "sharpe", "fills", "fees"]
            ],
            flush=True,
        )
    dates = list(market.sessions)
    index = market.daily[SP]
    curves["sp500"] = [
        scenarios[0]["capital"] * index[d].c / index[dates[0]].o for d in dates
    ]
    index_stats = stats(curves["sp500"], curves["sp500"], scenarios[0]["capital"])
    comparison = [
        dict(date=d, **{k: v[i] for k, v in curves.items()})
        for i, d in enumerate(dates)
    ]
    rows(run / "comparison.csv", summaries)
    rows(run / "benchmarks.csv", comparison)
    save(
        run / "summary.json",
        dict(
            scenarios=summaries,
            index_daily=index_stats,
            checks=checks,
            first=dates[0],
            last=dates[-1],
            days=len(dates),
            slots=sum(map(len, market.sessions.values())),
        ),
    )
    print("PASS", len(dates), index_stats, flush=True)


if __name__ == "__main__":
    main()
