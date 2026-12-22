"""Fixed before running. Side-effect scope is a single previously reserved run."""

import argparse, json, sys, shutil, platform
from pathlib import Path
from studies.manage import verify
from .variants import RULES, POOL
from .opt_market import prepare, sha, tape, COMMON, EXTRA, SYMS
from .market import BASE, END, rows, save
from .opt_replay import simulate
from .report import table


def main():
    p = argparse.ArgumentParser()
    for name in ("data-dir", "extra-dir", "baseline", "output-dir"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    root = BASE.parents[1] / "results" / "futu_turtle"
    run = args.output_dir.resolve()
    assert (
        run.parent == root
        and run.name.isdecimal()
        and args.baseline.resolve() == root / "005"
    )
    assert args.data_dir.resolve() == root / "reference/us_v1"
    record = json.loads((run / "run.json").read_text())
    assert record["references"] == verify("futu_turtle")
    assert (
        json.loads((args.baseline / "run.json").read_text())["references"]
        == record["references"]
    )
    shutil.copytree(BASE, run / "code")
    save(
        run / "source.json",
        {
            str(f.relative_to(run / "code")): sha(f)
            for f in (run / "code").rglob("*")
            if f.is_file()
        },
    )
    save(
        run / "candidates.json",
        dict(
            variants=RULES,
            pools=POOL,
            python=platform.python_version(),
            argv=sys.argv,
            primary=SYMS,
            other=EXTRA,
            interest=0.048,
            slip=5,
            limit=2,
            risk=0.01,
            capital=60000,
        ),
    )
    data = prepare(args.data_dir, args.extra_dir, run)
    standard = tape(data, SYMS, END)
    main = []
    train = []
    reset = []
    probes = []
    selector = []
    hist = args.baseline / "margin2"

    def comparison(x):
        for name, arr, fields in [
            (
                "orders",
                x.orders,
                ["time", "symbol", "side", "reason", "qty", "fill", "cash", "fees"],
            ),
            (
                "equity_curve",
                x.hour,
                ["time", "equity", "cash", "layers", "TSLA", "NVDA", "LLY", "AAPL"],
            ),
        ]:
            old = table(hist / (name + ".csv"))
            assert len(arr) == len(old), (name, len(arr), len(old))
            for i, (r, orig) in enumerate(zip(arr, old)):
                for f in fields:
                    if f in ("time", "symbol", "side", "reason"):
                        assert str(r[f]) == orig[f], (name, i, f, r[f], orig[f])
                    else:
                        assert abs(r[f] - float(orig[f])) < 1e-6, (
                            name,
                            i,
                            f,
                            r[f],
                            orig[f],
                        )
        print("005 parity PASS", len(x.orders), len(x.hour), flush=True)

    for tag, group, title, rule in RULES:
        r = simulate(standard, SYMS, rule, folder=run / tag)
        if tag == "base":
            comparison(r)
        meta = dict(tag=tag, group=group, title=title)
        main.append(dict(**meta, **r.metrics))
        x = simulate(standard, SYMS, rule, year=2025)
        train.append(dict(**meta, **x.metrics))
        assert abs(x.metrics["total"] - r.metrics["y25"]) < 1e-9
        assert x.orders == [o for o in r.orders if o["time"].year == 2025]
        print(
            tag,
            *[round(r.metrics[k], 4) for k in ("total", "mdd", "sharpe", "y25", "y26")],
            flush=True,
        )
    rows(run / "main.csv", main)
    rows(run / "train.csv", train)
    picks = {}
    for g in ("选股", "入场", "加仓", "出场", "仓位"):
        options = [
            x
            for x in train
            if x["group"] == g
            and x["closed"] >= 10
            and x["mdd"] >= train[0]["mdd"] - 0.02
            and x["sharpe"] > train[0]["sharpe"]
        ]
        picks[g] = max(options, key=lambda x: x["sharpe"])["tag"] if options else None
    save(run / "picks2025.json", picks)
    print("screen", picks, flush=True)
    for tag, g, title, rule in RULES:
        v = simulate(standard, SYMS, rule, year=2026)
        reset.append(dict(tag=tag, group=g, title=title, **v.metrics))
    rows(run / "reset2026.csv", reset)

    def probe(key, symbols=SYMS, until=END, inputs=None, **kw):
        panel = (
            tape(data, symbols, until, **(inputs or {}))
            if symbols != SYMS or inputs
            else standard
        )
        for tag, _, _, rule in RULES:
            x = simulate(panel, symbols, rule, **kw)
            probes.append(dict(test=key, syms=" ".join(symbols), tag=tag, **x.metrics))
        print("probe", key, flush=True)

    probe("slip10", slip=10)
    probe("rate6", rate=0.06)
    probe("reverse", list(reversed(SYMS)))
    probe("lag_hour", inputs={"delay": True})
    probe("lag_day", inputs={"lag_day": True})
    for omit in SYMS:
        probe("omit_" + omit[3:], [s for s in SYMS if s != omit])
    rows(run / "stress.csv", probes)
    for j in range(len(EXTRA)):
        probe("extra_" + str(j), (EXTRA + EXTRA)[j : j + 4], COMMON)
    rows(run / "probes.csv", probes)
    for name, basket in [
        ("original", SYMS),
        ("extra10", EXTRA),
        ("all14", SYMS + EXTRA),
    ]:
        panel = tape(data, basket, COMMON)
        for tag, g, title, rule in POOL:
            x = simulate(panel, basket, rule, folder=run / (name + "_" + tag))
            selector.append(dict(pool=name, tag=tag, title=title, **x.metrics))
    rows(run / "selection.csv", selector)
    # Fixed buy-and-hold benchmark from matching 005.
    bench = table(args.baseline / "benchmarks.csv")
    assert len(bench) == len(standard) and all(
        r["date"] == d[0].isoformat() for r, d in zip(bench, standard)
    )
    rows(
        run / "bench.csv",
        [{k: r[k] for k in ("date", "equal", "sp500")} for r in bench],
    )
    save(
        run / "baseline_hashes.json",
        {
            str(f.relative_to(args.baseline)): sha(f)
            for f in [
                hist / "orders.csv",
                hist / "equity_curve.csv",
                args.baseline / "benchmarks.csv",
            ]
        },
    )
    print("PASS", len(main), len(probes), len(selector), flush=True)


if __name__ == "__main__":
    main()
