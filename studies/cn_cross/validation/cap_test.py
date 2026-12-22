"""Reconcile controls, account paths and paired changes in the entry-cap experiment."""

import json
import math
from pathlib import Path
import sys
from zipfile import ZipFile

import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import PIN, book, read, write, worst
from studies.cn_cross.validation.metrics import BLOCKS, interval


def validate(prior, run, data):
    assert (
        __debug__
        and prior == Path("results/cn_cross/004")
        and run.resolve().parent == prior.resolve().parent
    )
    assert run.resolve() != prior.resolve() and not run.is_symlink()
    assert (
        verify("cn_cross") == json.loads((run / "run.json").read_bytes())["references"]
    )
    path = prior / "CSI300_cross_risk.zip"
    assert digest(path) == PIN
    with ZipFile(path) as z:
        for row in z.read("SHA256SUMS").decode().splitlines():
            sha, name = row.split("  ", 1)
            assert digest(Path(name)) == sha
    identical = []
    for tag in ("base", "r050"):
        for src in sorted((prior / "accounts" / tag).glob("*/*")):
            dest = run / src.relative_to(prior)
            assert digest(src) == digest(dest)
            identical.append(dict(path=str(src.relative_to(prior)), sha=digest(src)))
    assert len(identical) == 48
    inputs = json.loads((run / "inputs.json").read_bytes())
    assert inputs == json.loads((prior / "inputs.json").read_bytes())
    assert (
        data == Path(inputs["data"])
        and digest(data / "manifest.json") == inputs["manifest"]
    )
    assert digest(run / "bars.npy") == inputs["bar_sha"]
    design = json.loads((run / "design.json").read_bytes())
    assert design["risk_bp"] == dict(base=100, cap20=100, r050=50)
    assert design["size_caps"] == {"cap20": 0.2}
    assert digest(run / "plan.md") == design["plan"]
    days = inputs["days"][-2418:]
    actions = {
        (r["symbol"], r["ex"]): float(r["multiplier"])
        for r in read(data / "cn_actions.csv")
    }
    bars = np.load(run / "bars.npy", mmap_mode="r")
    raw = {s: bars[i, -2418:, :] for i, s in enumerate(inputs["symbols"])}
    t = run / "metrics"
    periods = {
        (r["scenario"], r["case"], r["period"]): r for r in read(t / "periods.csv")
    }
    out = []
    diagnostics = []
    portfolios = {}
    matched = []
    stress = [
        ("2019-04-08", "2020-03-27"),
        ("2021-09-23", "2022-08-03"),
        ("2024-11-07", "2025-04-11"),
    ]
    for tag, bp in design["risk_bp"].items():
        for case in "ABCD":
            folder = run / "accounts" / tag / case
            account = book(folder, days, raw, actions)
            nav = account["eq"]
            portfolios[tag, case] = np.diff(nav) / nav[:-1]
            limited = 0
            buys = [s for s in read(folder / "signals.csv") if s["side"] == "BUY"]
            for s in buys:
                eq = float(s["equity"])
                risk = eq * (bp / 10000)
                assert math.isclose(float(s["risk"]), risk, abs_tol=1e-8)
                qty = math.floor(risk / (float(s["atr"]) * 2) / 100) * 100
                upper = math.floor(eq * 0.2 / float(s["price"]) / 100) * 100
                expected = min(qty, upper) if tag == "cap20" else qty
                limited += int(expected < qty)
                assert expected == int(s["requested"])
            w = account["values"].max(axis=0) / nav
            diagnostics.append(
                dict(
                    scenario=tag,
                    case=case,
                    signals=len(buys),
                    cut=limited,
                    trades=len(account["loc"]),
                    error=account["error"],
                    days=len(nav) - 1,
                )
            )
            gate = all(
                float(periods[tag, case, p]["sharpe"]) > 1
                and float(periods[tag, case, p]["rate"]) >= 0.8
                for p in ("all", "post")
            )
            gate = gate and float(periods[tag, case, "all"]["drawdown"]) >= -0.25
            for p, start in (("all", 0), ("post", 1217)):
                r = periods[tag, case, p]
                peak_idx, trough_idx, dd = worst(nav, start, 2417)
                assert abs(float(r["drawdown"]) - min(dd)) < 1e-10
                out.append(
                    dict(
                        **r,
                        passes=gate,
                        peak=days[peak_idx],
                        trough=days[trough_idx],
                        largest=w[start + 1 :].max(),
                        avg_largest=w[start + 1 :].mean(),
                        worst20=(nav[start + 20 :] / nav[start:-20] - 1).min(),
                    )
                )
            for a, b in stress:
                matched.append(
                    dict(
                        scenario=tag,
                        case=case,
                        start=a,
                        end=b,
                        ret=nav[days.index(b)] / nav[days.index(a)] - 1,
                        top=w[days.index(a)],
                    )
                )
            del account
    paired = []
    for name, a, b in [("cap80", "A", "B"), ("R4_long", "C", "D")]:
        # Columns are uncapped Turtle, uncapped F10, capped Turtle, capped F10.
        mat = np.column_stack(
            [portfolios[tag, k] for tag in ("base", "cap20") for k in (a, b)]
        )
        for p, start in [("all", 0), ("post", 1217)]:
            for block in BLOCKS:
                rows = interval(mat[start:], p, block)
                blockset = {r["comparison"]: r["delta"] for r in rows}
                check = blockset["D-B"] - blockset["C-A"]
                assert abs(check - blockset["interaction"]) < 1e-10
                for r in rows:
                    desc = {
                        "D-B": "cap_F10",
                        "C-A": "cap_Turtle",
                        "B-A": "F10_plain",
                        "D-C": "F10_cap",
                        "interaction": "interaction",
                    }
                    what = desc.get(r.pop("comparison"))
                    if what:
                        paired.append(dict(pool=name, contrast=what, **r))
    assert len(paired) == 60
    for name, rows in [
        ("verified", identical),
        ("cap_curves", out),
        ("cap_check", diagnostics),
        ("cap_stress", matched),
        ("cap_paired", paired),
    ]:
        write(t / (name + ".csv"), rows)
    print(
        json.dumps(
            dict(
                identical=len(identical),
                source=PIN,
                script=digest(Path(__file__)),
                signals=sum(x["signals"] for x in diagnostics),
                trades=sum(x["trades"] for x in diagnostics),
                days=sum(x["days"] for x in diagnostics),
                max_error=max(x["error"] for x in diagnostics),
                passes=sum(r["passes"] for r in out if r["period"] == "all"),
                sharpe_tests=len(paired),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    validate(*map(Path, sys.argv[1:]))
