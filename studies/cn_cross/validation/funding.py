"""Independent daily holdings, accounting and diversification for each path."""

from pathlib import Path
import csv
import json
import sys
from math import fsum
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.validation.pyramid import audit, Inputs


def weights(values, nav):
    if not values:
        return (0.0,) * 8
    a = sorted(values, reverse=True)
    invested = fsum(a)
    top3 = fsum(a[:3])
    hhi = fsum(x * x for x in a) / invested**2
    effective = 1 / hhi
    assert 1.0 - 1e-9 <= effective <= len(a) + 1e-8
    return (
        len(a),
        invested / nav,
        a[0] / nav,
        top3 / nav,
        a[0] / invested,
        top3 / invested,
        effective,
        hhi,
    )


def save(handle, rows):
    if not rows:
        return
    w = csv.DictWriter(handle, fieldnames=list(rows[0]))
    if handle.tell() == 0:
        w.writeheader()
    w.writerows(rows)


def run(out, data):
    assert __debug__ and out.resolve().parent == ROOT.resolve()
    assert json.loads((out / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    meta = json.loads((out / "design.json").read_bytes())
    assert (
        meta["plan"] == digest(out / "plan.md")
        and len(read(out / "verified.csv")) == 234
    )
    inactive = {
        (x["mode"], x["case"]) for x in json.loads((out / "disabled.json").read_bytes())
    }
    v = Inputs(out, data)
    dest = out / "audit"
    dest.mkdir()
    checks = []
    with (
        (dest / "trades.csv").open("x", encoding="utf-8-sig", newline="") as f,
        (dest / "legs.csv").open("x", encoding="utf-8-sig", newline="") as g,
    ):
        for m, (rate, step) in meta["policies"].items():
            with exclusive():
                for k, ref in meta["pools"].items():
                    if (m, k) in inactive:
                        continue
                    folder = out / "accounts" / m / k
                    daily = [[] for _ in range(2417)]
                    t, detail, c = audit(
                        folder, m, k, v, v.pools[ref], rate, step, holdings=daily
                    )
                    report = read(folder / "equity_curve.csv")
                    nav = np.array([float(r["equity"]) for r in report])
                    cash = np.array([float(r["cash"]) for r in report])
                    assert min(nav) > 0 and (m.startswith("U") or min(cash) >= 0)
                    if m.startswith("U"):
                        assert (
                            c["cash"] == 0
                            and c["part"] == 0
                            and all(not r["partial"] for r in t)
                        )
                    arr = np.array(
                        [
                            weights(row, amount)
                            for row, amount in zip(daily, nav, strict=True)
                        ]
                    )
                    np.testing.assert_allclose(
                        arr[:, 1] * nav,
                        [float(r["market_value"]) for r in report],
                        atol=1.0e-5,
                        rtol=1.0e-12,
                    )
                    np.testing.assert_allclose(
                        arr[:, 0], [int(r["positions"]) for r in report], atol=0
                    )
                    np.testing.assert_allclose(
                        nav,
                        cash
                        + arr[:, 1] * nav
                        + np.array([float(r["receivable"]) for r in report]),
                        atol=1.0e-5,
                        rtol=1.0e-12,
                    )
                    np.savez_compressed(
                        dest / (m + "_" + k + ".npz"),
                        nav=nav,
                        cash=cash,
                        names=arr[:, 0],
                        gross=arr[:, 1],
                        top1=arr[:, 2],
                        top3=arr[:, 3],
                        weight=arr[:, 4],
                        weight3=arr[:, 5],
                        effective=arr[:, 6],
                        hhi=arr[:, 7],
                    )
                    save(f, t)
                    save(g, detail)
                    checks.append(c)
            print(m, len(checks), max(r["max_error"] for r in checks), flush=True)
    write(dest / "checks.csv", checks)
    assert len(checks) + len(inactive) == 180
    print(
        {
            k: sum(r[k] for r in checks)
            for k in ("days", "trades", "orders", "attempts", "fills")
        }
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
