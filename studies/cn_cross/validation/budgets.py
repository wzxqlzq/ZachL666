"""Sensitivity to per-entry risk. Keep all five levels and both periods."""

from pathlib import Path
import json
import sys
from math import floor, isclose
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.validation.metrics import interval
from vnpy_research.random_control import read
from vnpy_research.reporting import write_json, write_csv


def check(run, prior):
    assert (
        __debug__
        and run.resolve().parent
        == prior.resolve().parent
        == Path("results/cn_cross").resolve()
    )
    assert (
        verify("cn_cross") == json.loads((run / "run.json").read_bytes())["references"]
    )
    tags = json.loads((run / "design.json").read_bytes())["risk_bp"]
    ref = run.parent / "reference/size_v1"
    confirmed = read(ref / "verified.csv")
    assert len(confirmed) == 10 and all(r["matched"] == "True" for r in confirmed)
    controls = {(int(r["bp"]), r["period"]): r for r in read(ref / "metrics.csv")}
    matched = 0
    for src in (prior / "accounts/base").glob("*/*"):
        assert digest(src) == digest(run / src.relative_to(prior))
        matched += 1
    assert matched == 24
    periods = {
        (r["scenario"], r["case"], r["period"]): r
        for r in read(run / "metrics/periods.csv")
    }
    assert len(periods) == 60
    interval_rows, table = [], []
    sizes = 0
    for tag, bp in tags.items():
        matrix = []
        for k in "ABCD":
            path = run / "accounts" / tag / k
            curve = read(path / "equity_curve.csv")
            nav = np.array([1e7, *[float(r["equity"]) for r in curve]])
            matrix.append(np.diff(nav) / nav[:-1])
            for sig in read(path / "signals.csv"):
                if sig["side"] != "BUY":
                    continue
                risk = float(sig["equity"]) * (bp / 10000)
                assert isclose(float(sig["risk"]), risk, abs_tol=1e-8)
                assert (
                    int(sig["requested"])
                    == floor(risk / (2 * float(sig["atr"])) / 100) * 100
                )
                sizes += 1
            gates = []
            for p, source in [("all", "full"), ("post", "2022+")]:
                s = periods[tag, k, p]
                if k == "C":
                    refrow = controls[bp, source]
                    for field, refname, multiple in [
                        ("annual", "annual", 100),
                        ("sharpe", "sharpe", 1),
                        ("drawdown", "dd", 100),
                        ("total", "cumulative", 100),
                    ]:
                        assert isclose(
                            float(s[field]) * multiple,
                            float(refrow[refname]),
                            abs_tol=1e-8,
                        )
                gates.extend((float(s["sharpe"]) > 1, float(s["rate"]) >= 0.80))
            passed = all(gates) and float(periods[tag, k, "all"]["drawdown"]) >= -0.25
            for p in ("all", "post"):
                table.append(dict(bp=bp, passes=passed, **periods[tag, k, p]))
        series = np.column_stack(matrix)
        for p, data in [("all", series), ("post", series[-1200:])]:
            for row in interval(data, p, 60):
                interval_rows.append(dict(bp=bp, **row))
    write_csv(run / "metrics/budgets.csv", table)
    write_csv(run / "metrics/contrasts.csv", interval_rows)
    write_json(
        run / "checks.json",
        dict(
            prior=prior.name,
            identical_files=matched,
            cn_size_periods=len(controls),
            buy_signals=sizes,
            gates_passed=[
                (r["case"], r["bp"])
                for r in table
                if r["period"] == "all" and r["passes"]
            ],
        ),
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]), Path(sys.argv[2]))
