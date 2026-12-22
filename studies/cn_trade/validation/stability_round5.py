"""Paired tests over the distinct observed daily NAVs of rounds 1 through 5."""

from bisect import bisect_left
import json
from pathlib import Path
import sys
import numpy as np

from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.strategies.round5 import NAMES, SCENARIOS, CONTROLS
from studies.cn_trade.validation.round1 import rows, save, same, START
from studies.cn_trade.validation.stability_round4 import sr, sample_scores
from studies.manage import digest


def main(run):
    check(run)
    plan = json.loads((run / "design.json").read_bytes())
    assert digest(run / "source/experiments/round5_plan.md") == plan["plan"]
    out = run / "metrics"
    accounts = {
        (r["scenario"], r["case"], r["period"]): r for r in rows(out / "accounts.csv")
    }
    tables = []
    names = {}
    paths = []

    def register(tag, series, name):
        x = np.array([START] + [float(r[name]) for r in series])
        code = x.tobytes()
        if code not in names:
            names[code] = len(paths)
            paths.append(x)
        j = names[code]
        tables.append(dict(run=tag, case=name, path=j + 1))
        return j

    data = rows(out / "daily.csv")
    dates = [x["day"] for x in data]
    known = {}
    for tag, h in plan["previous_daily"].items():
        f = run / f"prior/{tag}.csv"
        assert digest(f) == h
        prior = rows(f)
        assert [r["day"] for r in prior] == dates
        for k in prior[0]:
            if k == "day" or (tag == "006" and not k.startswith("base_")):
                continue
            known[tag, k] = register(tag, prior, k)
    ix = {k: register(run.name, data, "base_" + k) for k in NAMES}
    for k, old in CONTROLS.items():
        assert ix[k] == known["006", "base_" + old]
    assert len(tables) == 75
    print(len(tables), "nominal", len(paths), "distinct")
    x = np.array(paths).T
    returns = np.diff(x, axis=0) / x[:-1]
    ci = []
    yearly = []
    omit = []
    for tag, i in [("all", 0), ("post", bisect_left(dates, "2022"))]:
        rates = returns[i:]
        s = sr(rates)
        for k, j in ix.items():
            same(s[j], float(accounts["base", k, tag]["sharpe"]))
        for b in plan["blocks"]:
            boot = sample_scores(rates, b, plan)
            radius = np.quantile(np.ptp(boot - s, axis=1), 0.95)
            for k, j in ix.items():
                for base in ["V1", "V0"]:
                    if k == base:
                        continue
                    y = ix[base]
                    diff = s[j] - s[y]
                    lo, hi = np.quantile(boot[:, j] - boot[:, y], [0.025, 0.975])
                    ci.append(
                        dict(
                            case=k,
                            control=base,
                            period=tag,
                            block=b,
                            diff=diff,
                            lo=lo,
                            hi=hi,
                            adjusted_lo=diff - radius,
                            adjusted_hi=diff + radius,
                            paths=len(paths),
                        )
                    )
            print(tag, b, "checked")
        for y in range(int(dates[i][:4]), 2027):
            left, right = [bisect_left(dates, str(d)) for d in (y, y + 1)]
            vals = sr(np.vstack([returns[i:left], returns[right:]]))
            omit.append(
                dict(period=tag, exclude=y, **{k: vals[j] for k, j in ix.items()})
            )
            if tag == "all":
                subset = x[left : right + 1]
                r = subset[-1] / subset[0] - 1
                dd = (subset / np.maximum.accumulate(subset, axis=0) - 1).min(axis=0)
                score = sr(returns[left:right])
                for k, j in ix.items():
                    yearly.append(
                        dict(
                            case=k, year=y, total=r[j], sharpe=score[j], drawdown=dd[j]
                        )
                    )
    decisions = []
    for k in list(NAMES)[2:]:
        pair = [
            (accounts["base", k, p], accounts["base", "V1", p]) for p in ("all", "post")
        ]
        flags = {
            f: all(
                (float(a[f]) - float(c[f])) * sign > 0
                if f in ("annual", "sharpe")
                else (float(a[f]) - float(c[f])) * sign >= 0
                for a, c in pair
            )
            for f, sign in zip(
                ("annual", "sharpe", "drawdown", "ratio"), (1, 1, 1, -1), strict=True
            )
        }
        stress = sum(
            float(accounts[t, k, p]["sharpe"]) > float(accounts[t, "V1", p]["sharpe"])
            for t in SCENARIOS
            if t != "base"
            for p in ("all", "post")
        )
        lower = next(
            r["adjusted_lo"]
            for r in ci
            if r["case"] == k
            and r["control"] == "V1"
            and r["period"] == "all"
            and r["block"] == 60
        )
        decisions.append(
            dict(
                case=k,
                **flags,
                stress=stress,
                lower=lower,
                passed=all(flags.values()) and stress == 8 and lower > 0,
            )
        )
    for f, table in [
        ("intervals", ci),
        ("annual", yearly),
        ("omit", omit),
        ("decisions", decisions),
        ("screen", tables),
    ]:
        save(out / (f + ".csv"), table)
    snap(
        run,
        "validation/stability_round4.py",
        "validation/stability_round5.py",
        "validation/test_stability_round4.py",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
