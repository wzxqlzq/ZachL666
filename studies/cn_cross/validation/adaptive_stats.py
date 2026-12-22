"""Return-level verification and paired tests for the prespecified entry and exit changes."""

import json
import sys
import hashlib
from pathlib import Path
from collections import defaultdict
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.adaptive import (
    grid,
    rootkey,
    raw,
    fixed,
    stress_set,
    ANCHORS,
)
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.drawdown import write, read, INITIAL
from studies.cn_cross.validation.metrics import performance, sharpe
from studies.cn_cross.validation.pyramid_stats import resample


def score(root):
    assert root.resolve().parent == ROOT.resolve() and __debug__
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    src = json.loads((root / "source.json").read_bytes())
    for f, h in src["sources"].items():
        assert digest(root / "source" / f) == h
    design = grid()
    assert design == json.loads((root / "design.json").read_bytes())["grid"]
    days = json.loads((root / "days.json").read_bytes())
    assert len(days) == 2417 and days[1216] == "2021-12-31"
    by = defaultdict(dict)
    paths = {}
    returns = {}
    stages = []
    families = []
    annual = []
    cases = []
    stages_by_key = []
    summary = []
    years = np.array([int(x[:4]) for x in days])
    numeric = set(
        "sharpe drawdown annual pre_sharpe post_sharpe pre_drawdown post_drawdown peak heatmax next_any next_rate align_cuts trim_events turnover usage entries adds effective capavg".split()
    )
    for stage in ("normal", "stress"):
        checks = read(root / (stage + "_audit.csv"))
        with np.load(root / (stage + "_nav.npz")) as nv:
            assert len(nv.files) == len(checks)
            for rawrow, audit in zip(
                read(root / (stage + ".csv")), checks, strict=True
            ):
                item = {k: float(v) if k in numeric else v for k, v in rawrow.items()}
                key = item["strategy"]
                scene = item["scenario"]
                assert key == audit["strategy"] and scene == audit["scenario"]
                assert (
                    float(audit["max_error"]) < 1e-5
                    and float(audit["max_line_error"]) < 1e-9
                )
                assert int(audit["align_cuts"]) == item["align_cuts"]
                nav = np.r_[INITIAL, nv[scene + "_" + key]]
                r = np.diff(nav) / nav[:-1]
                for a, b, prefix in [
                    (0, len(days), ""),
                    (0, 1217, "pre_"),
                    (1217, len(days), "post_"),
                ]:
                    info = performance(nav[a : b + 1], r[a:b])
                    for name in ("sharpe", "drawdown", "annual"):
                        assert abs(info[name] - float(item[prefix + name])) < 1e-10
                assert (item["drawdown"] >= -0.3) == int(item["eligible"])
                if stage == "normal":
                    sig = hashlib.sha256(nav.tobytes()).hexdigest()
                    item["identical"] = paths.setdefault(sig, key)
                    returns[key] = r
                    trough = int(np.argmin(nav / np.maximum.accumulate(nav)))
                    high = int(nav[: trough + 1].argmax())
                    back = np.flatnonzero(nav[trough:] >= nav[high])
                    item.update(
                        t0=days[high - 1],
                        t1=days[trough - 1],
                        back=days[trough + back[0] - 1] if len(back) else "未收复",
                    )
                    omit = []
                    for year in range(2017, 2027):
                        sub = r[years == year]
                        omit.append(sharpe(r[years != year]))
                        annual.append(
                            dict(
                                strategy=key,
                                year=year,
                                ret=np.prod(1 + sub) - 1,
                                sharpe=sharpe(sub),
                                omit=omit[-1],
                            )
                        )
                    item["omit_min"] = min(omit)
                by[scene][key] = item
    rows = by["normal"]
    assert len(rows) == 184 and len(by) == 7
    chosen = stress_set(list(rows.values()))
    assert list(chosen) == [x["strategy"] for x in read(root / "chosen.csv")]
    for scene in by:
        if scene != "normal":
            assert set(by[scene]) == set(chosen)

    def desc(k):
        return (-rows[k]["sharpe"], k)

    ranked = sorted(rows, key=desc)
    post = sorted(rows, key=lambda k: (-rows[k]["post_sharpe"], k))
    for k in rows:
        rows[k]["rank_post"] = post.index(k) + 1
    with exclusive():
        samples = dict(
            zip(
                returns,
                resample(np.column_stack(list(returns.values())), 60),
                strict=True,
            )
        )
    distinct = {}
    grouping = defaultdict(list)
    for k in ranked:
        x = design[k]
        for purpose, ref in [
            ("orig", rootkey(x)),
            ("signal", fixed(x)),
            ("entry", raw(x)),
        ]:
            if k == ref:
                continue
            delta = rows[k]["sharpe"] - rows[ref]["sharpe"]
            boot = samples[k] - samples[ref]
            lo, hi = np.quantile(boot, [0.025, 0.975])
            distinct[k, ref] = boot - delta
            out = dict(
                strategy=k,
                reference=ref,
                kind=purpose,
                sharpe=rows[k]["sharpe"],
                delta=delta,
                low=lo,
                high=hi,
            )
            for name in [
                "post_sharpe",
                "annual",
                "drawdown",
                "peak",
                "turnover",
                "next_any",
                "trim_events",
                "capavg",
            ]:
                out[name] = rows[k][name] - rows[ref][name]
            cases.append(out)
            if purpose == "signal":
                grouping[x["rule"]].append(out)
            if purpose == "entry":
                grouping[x["align"]].append(out)
    half = np.quantile(np.max(np.abs(list(distinct.values())), axis=0), 0.95)
    for row in cases:
        row.update(sim_low=row["delta"] - half, sim_high=row["delta"] + half)
    for category in "VTBWLH":
        data = grouping[category]
        assert len(data) == (24 if category in "VTBW" else 40)
        summary.append(
            dict(
                category=category,
                count=len(data),
                wins=sum(x["delta"] > 1e-10 for x in data),
                unchanged=sum(abs(x["delta"]) <= 1e-10 for x in data),
                both=sum(x["delta"] > 1e-10 and x["post_sharpe"] > 1e-10 for x in data),
                mean=np.mean([x["delta"] for x in data]),
                median=np.median([x["delta"] for x in data]),
                post=np.mean([x["post_sharpe"] for x in data]),
                early=np.mean([x["next_any"] for x in data]),
                events=np.mean([x["trim_events"] for x in data]),
            )
        )

    def segment(tag, keys):
        pre = [k for k in keys if rows[k]["pre_drawdown"] >= -0.30]
        valid = [k for k in keys if rows[k]["drawdown"] >= -0.3]
        if not pre or not valid:
            return
        pick = min(pre, key=lambda k: (-rows[k]["pre_sharpe"], k))
        first = min(valid, key=desc)
        item = rows[pick]
        families.append(
            dict(
                scope=tag,
                items=len(keys),
                valid=len(valid),
                winner=first,
                sharpe=rows[first]["sharpe"],
                post=rows[first]["post_sharpe"],
                drawdown=rows[first]["drawdown"],
                annual=rows[first]["annual"],
                top_pre=pick,
                pre_sharpe=item["pre_sharpe"],
                later=item["post_sharpe"],
                later_rank=post.index(pick) + 1,
                later_base=rows[rootkey(design[pick])]["post_sharpe"],
            )
        )

    segment("all", ranked)
    segment("fixed", [k for k in rows if k.endswith("FR")])
    for book in ANCHORS:
        segment(
            book,
            [
                k
                for k in rows
                if design[k]["book"] == book and design[k]["center"] in (25, 26)
            ],
        )
    for m in "FVTBW":
        segment(
            m,
            [
                k
                for k, x in design.items()
                if x["book"] in ANCHORS and x["center"] in (25, 26) and x["rule"] == m
            ],
        )
    for a in "RLH":
        segment(
            a,
            [
                k
                for k, x in design.items()
                if x["book"] in ANCHORS and x["center"] in (25, 26) and x["align"] == a
            ],
        )
    for k in sorted(chosen, key=desc):
        x = design[k]
        ref = rootkey(x)
        item = dict(strategy=k, reference=ref, reason="|".join(chosen[k]))
        for scene in by:
            v = by[scene][k]
            base = by[scene][ref]
            for name in (
                "sharpe",
                "post_sharpe",
                "annual",
                "drawdown",
                "next_any",
                "peak",
            ):
                item[scene + "_" + name] = v[name]
            item[scene + "_delta"] = v["sharpe"] - base["sharpe"]
            for peer in dict.fromkeys([ref, fixed(x), raw(x)]):
                if peer != k and peer in by[scene]:
                    z = by[scene][peer]
                    stages.append(
                        dict(
                            strategy=k,
                            reference=peer,
                            scenario=scene,
                            sharpe=v["sharpe"],
                            delta=v["sharpe"] - z["sharpe"],
                            post=v["post_sharpe"] - z["post_sharpe"],
                            drawdown=v["drawdown"] - z["drawdown"],
                        )
                    )
        item["worst"] = min(item[scene + "_sharpe"] for scene in by)
        item["maxdd"] = min(item[scene + "_drawdown"] for scene in by)
        item["wins"] = sum(
            item[scene + "_delta"] > 1e-10 for scene in by if scene != "normal"
        )
        item["wins_all"] = sum(item[scene + "_delta"] > 1e-10 for scene in by)
        item["robust"] = int(item["maxdd"] >= -0.3)
        stages_by_key.append(item)
    for dest, out in [
        ("ranked", [rows[k] for k in ranked]),
        ("matched", cases),
        ("aggregates", summary),
        ("segments", families),
        ("years", annual),
        ("peers", stages),
        ("stress_summary", stages_by_key),
    ]:
        write(root / (dest + ".csv"), out)
    print(
        "rows",
        len(rows),
        "eligible",
        sum(int(x["eligible"]) for x in rows.values()),
        "distinct",
        len(paths),
        "selected",
        len(chosen),
        "comparisons",
        len(distinct),
        "width",
        half,
        "positive",
        sum(x["sim_low"] > 0 for x in cases),
    )


if __name__ == "__main__":
    score(Path(sys.argv[1]))
