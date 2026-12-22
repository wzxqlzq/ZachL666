"""Paired circular blocks and cross-period checks for registered directional contrasts."""

from bisect import bisect_left
import json
from pathlib import Path
import sys
import numpy as np

from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.strategies.round6 import NAMES, PAIRS
from studies.cn_trade.validation.round1 import rows, save, same, START
from studies.cn_trade.validation.stability_round4 import sr, sample_scores
from studies.manage import digest

COMPARISONS = (*PAIRS, *[(k, "B") for k in NAMES if k != "B"])


def main(run):
    check(run)
    design = json.loads((run / "design.json").read_bytes())
    assert digest(run / "source/experiments/round6_plan.md") == design["plan"]
    out = run / "metrics"
    a = {(x["mode"], x["case"], x["period"]): x for x in rows(out / "accounts.csv")}
    current = rows(out / "daily.csv")
    days = [r["day"] for r in current]
    paths = []
    registry = []
    unique = {}
    hashes = {}

    def add(tag, data, k):
        v = np.array([float(START)] + [float(t[k]) for t in data])
        code = v.tobytes()
        if code not in unique:
            unique[code] = len(paths)
            paths.append(v)
        j = unique[code]
        registry.append(dict(run=tag, case=k, path=j + 1))
        return j

    for version in ("002", "004", "005", "006", "009"):
        f = run.parent / version / "metrics/daily.csv"
        hashes[version] = digest(f)
        v = rows(f)
        assert [r["day"] for r in v] == days
        for k in list(v[0])[1:]:
            if version in ("006", "009") and not k.startswith("base_"):
                continue
            add(version, v, k)
    assert len(paths) == 61 and len(registry) == 75
    ix = {k: add(run.name, current, "actual_" + k) for k in NAMES}
    assert ix["B"] < 61
    print(len(registry), "registered", len(paths), "distinct", flush=True)
    matrix = np.array(paths).T
    rates = np.diff(matrix, axis=0) / matrix[:-1]
    order = list(NAMES)
    fixed = np.array(
        [[float(START)] + [float(t["fixed_" + k]) for t in current] for k in order]
    ).T
    fixed_rates = np.diff(fixed, axis=0) / fixed[:-1]
    assert np.allclose(fixed_rates[:, 0], rates[:, ix["B"]], rtol=0, atol=1e-12)
    comparisons = []
    omission = []
    rolling = []
    annual = []
    checks = []
    for tag, start in (("all", 0), ("post", bisect_left(days, "2022"))):
        r = rates[start:]
        fixed_r = fixed_rates[start:]
        point = sr(r)
        fpoint = sr(fixed_r)
        for k, j in ix.items():
            same(point[j], float(a["actual", k, tag]["sharpe"]))
            same(fpoint[order.index(k)], float(a["fixed", k, tag]["sharpe"]))
        for block in design["blocks"]:
            boot = sample_scores(r, block, design)
            fb = sample_scores(fixed_r, block, design)
            radius = np.quantile(np.ptp(boot - point, axis=1), 0.95)
            for k, b in COMPARISONS:
                j, lhs = ix[k], ix[b]
                diff = point[j] - point[lhs]
                lo, hi = np.quantile(boot[:, j] - boot[:, lhs], [0.025, 0.975])
                m, n = order.index(k), order.index(b)
                fl, fh = np.quantile(fb[:, m] - fb[:, n], [0.025, 0.975])
                comparisons.append(
                    dict(
                        period=tag,
                        block=block,
                        case=k,
                        control=b,
                        diff=diff,
                        lo=lo,
                        hi=hi,
                        adj_lo=diff - radius,
                        adj_hi=diff + radius,
                        fixed=fpoint[m] - fpoint[n],
                        fixed_lo=fl,
                        fixed_hi=fh,
                    )
                )
            print(tag, block, "complete", flush=True)
        for year in range(int(days[start][:4]), 2027):
            i, j = [bisect_left(days, str(z)) for z in (year, year + 1)]
            values = sr(np.vstack((rates[start:i], rates[j:])))
            omission.append(
                dict(period=tag, exclude=year, **{k: values[x] for k, x in ix.items()})
            )
            if tag == "all":
                nav = matrix[i : j + 1]
                gain = nav[-1] / nav[0] - 1
                worst = (nav / np.maximum.accumulate(nav, axis=0) - 1).min(axis=0)
                score = sr(rates[i:j])
                for k, x in ix.items():
                    annual.append(
                        dict(
                            case=k,
                            year=year,
                            total=gain[x],
                            sharpe=score[x],
                            drawdown=worst[x],
                        )
                    )
        for j in range(start + 756, len(days) + 1):
            if j < len(days) and days[j - 1][:7] == days[j][:7]:
                continue
            score = sr(rates[j - 756 : j])
            rolling.append(
                dict(
                    period=tag,
                    start=days[j - 756],
                    end=days[j - 1],
                    **{k: score[x] for k, x in ix.items()},
                )
            )
        for k, b in COMPARISONS:
            windows = [w for w in rolling if w["period"] == tag]
            omit = [r for r in omission if r["period"] == tag]
            common = {"period": tag, "case": k, "control": b}
            hit = sum(w[k] > w[b] for w in windows)
            changes = {
                t: float(a["actual", k, tag][t]) - float(a["actual", b, tag][t])
                for t in ("annual", "sharpe", "drawdown", "ratio", "rate", "avg_hold")
            }
            checks.append(
                dict(
                    **common,
                    **changes,
                    windows=len(windows),
                    win=hit,
                    roll_fraction=hit / len(windows),
                    years=len(omit),
                    omitted_win=sum(o[k] > o[b] for o in omit),
                )
            )
    decisions = []
    for k, b in COMPARISONS:
        full, post = [r for r in checks if r["case"] == k and r["control"] == b]
        c = next(
            x
            for x in comparisons
            if x["period"] == "all"
            and x["case"] == k
            and x["control"] == b
            and x["block"] == 60
        )
        if b != "B":
            ok = full["sharpe"] * post["sharpe"] > 0 and (
                c["adj_lo"] > 0 or c["adj_hi"] < 0
            )
        else:
            ok = (
                all(
                    x["annual"] > 0
                    and x["sharpe"] > 0
                    and x["drawdown"] >= 0
                    and x["ratio"] <= 0
                    for x in (full, post)
                )
                and c["adj_lo"] > 0
                and full["roll_fraction"] >= 0.5
            )
        decisions.append(dict(case=k, control=b, passed=bool(ok)))
    for name, items in (
        ("intervals", comparisons),
        ("annual", annual),
        ("rolling", rolling),
        ("omit", omission),
        ("comparisons", checks),
        ("screen", registry),
        ("decisions", decisions),
    ):
        save(out / (name + ".csv"), items)
    with (out / "prior_sha256.json").open("x") as f:
        json.dump(hashes, f, indent=2)
    snap(
        run,
        "validation/stability_round4.py",
        "validation/stability_round6.py",
        "validation/test_stability_round4.py",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
