"""Confirm returns from NAV, then compare against the original of each family."""

import sys
import json
from pathlib import Path
import numpy as np
from studies.cn_cross.experiments.dynamic import BOOKS, grid, choose, null
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import INITIAL, read, write
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.validation.metrics import performance, sharpe
from studies.cn_cross.validation.pyramid_stats import resample
from studies.manage import digest, verify


def verify_rows(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    cfg = json.loads((root / "design.json").read_bytes())
    assert cfg["grid"] == grid()
    for name, h in cfg["sources"].items():
        assert digest(root / "source" / name) == h
    days = json.loads((root / "days.json").read_bytes())
    assert days[1216] == "2021-12-31" and len(days) == 2417
    cases = read(root / "normal.csv") + read(root / "stress.csv")
    checks = read(root / "audit.csv")
    assert len(checks) == len(cases)
    keep = {
        "strategy",
        "scenario",
        "kind",
        "group",
        "base",
        "excluded",
        "winner",
        "top3",
    }
    tables = {}
    with np.load(root / "nav.npz") as nv, np.load(root / "risk_bp.npz") as risk:
        for row, aud in zip(cases, checks, strict=True):
            item = {k: v if k in keep else float(v) for k, v in row.items()}
            key = item["strategy"]
            scene = item["scenario"]
            assert key == aud["strategy"] and scene == aud["scenario"]
            assert float(aud["max_error"]) < 1e-5 and int(aud["days"]) == len(days)
            if item["limit"]:
                assert float(aud["max_buy_heat"]) <= item["limit"] / 100 + 1e-10
            values = np.r_[INITIAL, nv[scene + "_" + key]]
            ret = np.diff(values) / values[:-1]
            for start, end, prefix in (
                (0, len(days), ""),
                (0, 1217, "pre_"),
                (1217, len(days), "post_"),
            ):
                stats = performance(values[start : end + 1], ret[start:end])
                for f in ["annual", "drawdown", "sharpe"]:
                    assert abs(stats[f] - item[prefix + f]) < 1e-10
            assert (item["drawdown"] >= -0.30) == item["eligible"]
            if scene == "normal":
                approx = risk[key] / 10000
                assert approx.shape == (2, len(days))
                assert abs(approx[0].max() - item["heatmax"]) <= 5.0001e-5
                assert abs(approx[1].max() - item["peak"]) <= 5.0001e-5
            tables.setdefault(scene, {})[key] = (item, ret)
    return tables, days


def stats(root):
    tables, days = verify_rows(root)
    main = tables["normal"]
    rows = {k: v[0] for k, v in main.items()}

    def orig(k):
        return null(rows[k]["base"])

    selected = choose(list(rows.values()))
    assert list(selected) == [r["strategy"] for r in read(root / "chosen.csv")]
    nx = sorted(rows, key=lambda k: (-rows[k]["sharpe"], k))
    post = sorted(rows, key=lambda k: (-rows[k]["post_sharpe"], k))
    earlier = sorted(
        (k for k in rows if rows[k]["pre_drawdown"] >= -0.3),
        key=lambda k: (-rows[k]["pre_sharpe"], k),
    )
    rr = np.column_stack([ret for x, ret in main.values()])
    with exclusive():
        boot = dict(zip(main, resample(rr, 60), strict=True))
    contrasts = []
    changes = []
    growth = []
    segments = []
    stress = []
    summary = []
    for key, x in rows.items():
        if key == orig(key):
            continue
        changes.append(
            boot[key] - boot[orig(key)] - x["sharpe"] + rows[orig(key)]["sharpe"]
        )
    assert len(changes) == 105
    width = np.quantile(np.max(np.abs(changes), axis=0), 0.95)
    years = np.array([int(d[:4]) for d in days])
    for key in nx:
        x = rows[key]
        ref = orig(key)
        b = rows[ref]
        gap = x["sharpe"] - b["sharpe"]
        low, high = np.quantile(boot[key] - boot[ref], [0.025, 0.975])
        point = 0 if key == ref else width
        cap = rows[key[:7] + "_N00"]
        risk = rows[key[:3] + "_C00_" + key[-3:]]
        cross = x["sharpe"] - cap["sharpe"] - risk["sharpe"] + b["sharpe"]
        ret = main[key][1]
        minima = []
        for year in sorted(set(years)):
            this = ret[years == year]
            other = sharpe(ret[years != year])
            minima.append(other)
            growth.append(
                dict(
                    strategy=key,
                    year=int(year),
                    ret=np.prod(1 + this) - 1,
                    sharpe=sharpe(this),
                    omit=other,
                    delta=sharpe(this) - sharpe(main[ref][1][years == year]),
                )
            )
        contrasts.append(
            dict(
                strategy=key,
                reference=ref,
                group=x["group"],
                eligible=int(x["eligible"]),
                sharpe=x["sharpe"],
                delta=gap,
                low=low,
                high=high,
                simlow=gap - point,
                simhigh=gap + point,
                post=x["post_sharpe"] - b["post_sharpe"],
                annual=x["annual"] - b["annual"],
                drawdown=x["drawdown"] - b["drawdown"],
                peak=x["peak"] - b["peak"],
                usage=x["usage"] - b["usage"],
                cross=cross,
                post_rank=post.index(key) + 1,
                omit_min=min(minima),
            )
        )
    for tag, subset in [("ALL", nx)] + [
        (k, [y for y in nx if rows[y]["base"] == k]) for k in BOOKS
    ]:
        prior = next(k for k in earlier if k in subset)
        segments.append(
            dict(
                family=tag,
                chosen=prior,
                eligible=sum(k in earlier for k in subset),
                pre=rows[prior]["pre_sharpe"],
                pre_dd=rows[prior]["pre_drawdown"],
                post=rows[prior]["post_sharpe"],
                post_dd=rows[prior]["post_drawdown"],
                rank=post.index(prior) + 1,
                post_base=rows[orig(prior)]["post_sharpe"],
            )
        )
        for category in ("base", "cap", "risk", "both", "G", "A", "all"):
            pool = [
                k
                for k in subset
                if category in ("all", rows[k]["group"], rows[k]["kind"])
            ]
            ok = [k for k in pool if rows[k]["eligible"]]
            if not ok:
                continue
            leader = ok[0]
            x = rows[leader]
            beat = [
                k for k in ok if rows[k]["sharpe"] > rows[orig(k)]["sharpe"] + 1e-10
            ]
            npost = sum(
                rows[k]["post_sharpe"] > rows[orig(k)]["post_sharpe"] + 1e-10
                for k in beat
            )
            summary.append(
                dict(
                    family=tag,
                    category=category,
                    total=len(pool),
                    valid=len(ok),
                    higher=len(beat),
                    both=npost,
                    strategy=leader,
                    sharpe=x["sharpe"],
                    annual=x["annual"],
                    drawdown=x["drawdown"],
                    post=x["post_sharpe"],
                    peak=x["peak"],
                    heatmax=x["heatmax"],
                    usage=x["usage"],
                )
            )
    for k in selected:
        item = dict(strategy=k, why="|".join(selected[k]))
        for scene in ("normal", "double", "drop3", "pool"):
            x = tables[scene][k][0]
            b = tables[scene][orig(k)][0]
            for name in ("sharpe", "drawdown", "post_sharpe", "annual", "peak"):
                item[scene + "_" + name] = x[name]
            item[scene + "_delta"] = x["sharpe"] - b["sharpe"]
        stress.append(item)
    for name, out in [
        ("contrasts", contrasts),
        ("years", growth),
        ("periods", segments),
        ("comparison", stress),
        ("summary", summary),
    ]:
        write(root / (name + ".csv"), out)
    print(len(main), len(selected), len(changes), width, len(growth), segments[0])


if __name__ == "__main__":
    stats(Path(sys.argv[1]))
