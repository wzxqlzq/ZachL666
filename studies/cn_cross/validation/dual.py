"""Reconstruct all holdings daily, including two byte-matched control groups."""

import json
from pathlib import Path
import sys
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.validation.dual_audit import audit
from studies.cn_cross.validation.pyramid import audit as old_audit, Inputs
from studies.cn_cross.validation.funding import weights, save


def run(root, data):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    meta = json.loads((root / "design.json").read_bytes())
    assert meta["plan"] == digest(root / "plan.md")
    verified = read(root / "verified.csv")
    assert len(verified) == 72
    for r in verified:
        assert (
            digest(root / "tmp" / (r["mode"] + r["case"]) / Path(r["path"]).name)
            == r["sha"]
        )
    dest = root / "audit"
    dest.mkdir()
    v = Inputs(root, data)
    checks = []
    with (
        (dest / "trades.csv").open("x", encoding="utf-8-sig", newline="") as f,
        (dest / "legs.csv").open("x", encoding="utf-8-sig", newline="") as g,
    ):
        for m in [*meta["policies"], "limit050", "FP050"]:
            spec = meta["policies"].get(m)
            with exclusive():
                for k, ref in meta["pools"].items():
                    daily = [[] for _ in range(2417)]
                    if spec:
                        folder = root / "accounts" / m / k
                        t, legs, c = audit(
                            folder,
                            m,
                            k,
                            v,
                            v.pools[ref],
                            spec["risks"][0],
                            spec["step"],
                            daily,
                            spec=spec,
                        )
                        save(f, t)
                        save(g, legs)
                    else:
                        folder = root / "tmp" / (m + k)
                        _, _, c = old_audit(
                            folder,
                            "cap20" if m == "limit050" else m,
                            k,
                            v,
                            v.pools[ref],
                            0.005,
                            0.5,
                            daily,
                        )
                        c["mode"] = m
                    rows = read(folder / "equity_curve.csv")
                    nav = np.array([float(x["equity"]) for x in rows])
                    cash = np.array([float(x["cash"]) for x in rows])
                    arr = np.array(
                        [
                            weights(values, x)
                            for values, x in zip(daily, nav, strict=True)
                        ]
                    )
                    assert min(cash) >= 0 and min(nav) > 0
                    np.testing.assert_allclose(
                        arr[:, 0], [int(x["positions"]) for x in rows], atol=0
                    )
                    np.testing.assert_allclose(
                        nav * arr[:, 1],
                        [float(x["market_value"]) for x in rows],
                        atol=1e-5,
                        rtol=1e-12,
                    )
                    np.testing.assert_allclose(
                        nav,
                        cash
                        + nav * arr[:, 1]
                        + np.array([float(x["receivable"]) for x in rows]),
                        atol=1e-5,
                        rtol=1e-12,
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
                    checks.append(c)
            print(m, len(checks), max(r["max_error"] for r in checks))
    assert len(checks) == 114 and len(set(tuple(x) for x in checks)) == 1
    write(dest / "checks.csv", checks)
    for group in [checks[:-12], checks]:
        print(
            {
                key: sum(r[key] for r in group)
                for key in ("days", "trades", "orders", "attempts", "fills")
            }
        )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
