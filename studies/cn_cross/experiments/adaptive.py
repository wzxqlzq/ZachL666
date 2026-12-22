"""Entry/cap compatibility and price-dependent ceilings, with historical controls."""

from collections import defaultdict
from math import fsum
from pathlib import Path
from zipfile import ZipFile
from io import BytesIO, StringIO
from multiprocessing import get_context
import shutil
import sys
import csv
import lzma
import json
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.dynamic import prepare, PROBE, REFS
from studies.cn_cross.experiments.pursuit import merge
from studies.cn_cross.experiments.drawdown import write, INITIAL
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.strategies.adaptive import AdaptiveBook
from studies.cn_cross.strategies.adaptive_signal import Signals
from studies.cn_cross.validation.adaptive_size import audit
from studies.cn_cross.validation.adaptive_selection import diagnose
from studies.cn_cross.validation.dynamic_selection import compact, compare
from studies.cn_cross.validation.dynamic_exit import analyze
from vnpy_research.reporting import write_json

PIN = "6fef2a5910a218367c69b7030908a9b6357c75dd0c3bffbbe6b93ea94e5d146d"
ANCHORS = ("22N", "30A", "18A", "18N")
AIMS = (25, 26)


def label(book, c=25, m="F", a="R"):
    return f"{book}-{c}-{m}{a}"


def rootkey(x):
    return label(
        ("22N" if x["book"].endswith("N") else "30A") if x["entry"] != 18 else x["book"]
    )


def fixed(x):
    return label(x["book"], x["center"], "F", x["align"])


def raw(x):
    return label(x["book"], x["center"], x["rule"])


def grid():
    g = {}

    def put(b, c, m="F", a="R"):
        g[label(b, c, m, a)] = dict(
            book=b, entry=int(b[:2]), active=int(b[2] == "A"), center=c, rule=m, align=a
        )

    for b in ANCHORS:
        put(b, 25)
    for entry in (18, 20, 22, 23, 24, 25, 26, 28, 30):
        for flag in "NA":
            for c in (25, 26, 28, 30):
                put(f"{entry}{flag}", c)
    for b in ANCHORS:
        for c in AIMS:
            for m in "FVTBW":
                for a in "RLH":
                    put(b, c, m, a)
    assert len(g) == 184
    return g


def stress_set(rows):
    chosen = defaultdict(list)
    lookup = {x["strategy"]: x for x in rows}

    def first(part, why, count=1, prefix=""):
        pool = [x for x in part if float(x[prefix + "drawdown"]) >= -0.3]
        for x in sorted(
            pool, key=lambda x: (-float(x[prefix + "sharpe"]), x["strategy"])
        )[:count]:
            chosen[x["strategy"]].append(why)

    for b in ANCHORS:
        chosen[label(b)].append("control")
    chosen["30A-26-FR"].append("prior")
    first(rows, "overall", 5)
    first(rows, "pre", 1, "pre_")
    first([x for x in rows if x["rule"] == "F" and x["align"] == "R"], "fixed")
    for b in ANCHORS:
        first([x for x in rows if x["book"] == b and int(x["center"]) in AIMS], b)
    for m in "VTBW":
        first([x for x in rows if x["rule"] == m], m)
    for a in "LH":
        first([x for x in rows if x["align"] == a], a)
    for k in list(chosen):
        x = lookup[k]
        for ref in (fixed(x), raw(x), label(x["book"], x["center"])):
            if ref != k and "pair" not in chosen[ref]:
                chosen[ref].append("pair")
    return chosen


def inputs(root, data, design):
    assert (
        root.resolve().parent == ROOT.resolve() and not root.is_symlink() and __debug__
    )
    archived = Path("/mnt/data/cn_cross/033/CSI300_dynamic.zip")
    assert digest(archived) == PIN
    baseline = {}
    with ZipFile(archived) as z:
        assert json.loads(z.read("030/run.json"))["references"] == verify("cn_cross")
        for n in ("030", "031"):
            with np.load(BytesIO(z.read(n + "/nav.npz"))) as daily:
                for b, prior in [
                    ("22N", "S22"),
                    ("30A", "S30"),
                    ("18N", "P20"),
                    ("18A", "P20"),
                ]:
                    for c in (25, 26, 30):
                        oldkey = f"normal_{prior}_C{c}_" + (
                            "A10" if b.endswith("A") else "N00"
                        )
                        if oldkey in daily:
                            k = label(b, c)
                            if k in baseline:
                                assert np.array_equal(baseline[k], daily[oldkey])
                            baseline[k] = daily[oldkey]
    assert len(baseline) == 12
    with exclusive():
        h, v, calendar, _ = prepare(root, data, design)
    for d in ("strategies", "experiments", "validation"):
        for f in (CODE / d).glob("*adaptive*"):
            target = root / "source" / d / f.name
            assert not target.exists()
            shutil.copyfile(f, target)
    write_json(
        root / "source.json",
        dict(
            pin=PIN,
            controls=list(baseline),
            sources={
                str(p.relative_to(root / "source")): digest(p)
                for p in (root / "source").rglob("*")
                if p.is_file()
            },
        ),
    )
    write_json(root / "days.json", v.days[120:])
    return h, v, calendar, Signals(v), baseline


def trial(env, key, meta, scene, drop, writer):
    h, v, calendar, signals, old = env
    rate = 0.001 if scene == "double" else 0.0005
    p = dict(
        PROBE["F20T12" if meta["entry"] == 18 else "C22R100T12"],
        fee=rate,
        slip=rate,
        ceiling=meta["center"] / 100,
        budget=0.1 if meta["active"] else 0.0,
        active=bool(meta["active"]),
        mode=meta["rule"],
        gap={"R": None, "L": 0.0, "H": 0.02}[meta["align"]],
        priority=scene if scene in ("reverse", "trend") else "code",
    )
    if meta["entry"] != 18:
        p["caps"] = [meta["entry"] / 100]
    pool = v.pools[REFS[{"pool": "D", "tw8": "F"}.get(scene, "B")]]
    if drop:
        pool = [w.difference(drop) for w in pool]
    b = AdaptiveBook(h, v, p, pool).run(calendar, signals)
    check = audit(v, b)
    assert check["budget_cuts"] == b.cuts and check["budget_skips"] == b.skips
    prof = defaultdict(float)
    for t in b.done:
        prof[t["symbol"]] += t["net"]
    assert not set(drop).intersection(prof)
    for x in b.fills:
        writer.writerow(
            [
                scene,
                key,
                x["day"],
                x["symbol"],
                x["entry"],
                x["signal"],
                x["side"],
                x["layer"],
                x["qty"],
                x["price"],
                x["reason"],
            ]
        )
    account = dict(
        nav=np.array([x["nav"] for x in b.daily]),
        marked=b.marked,
        pnl=prof,
        entries=len(b.done),
        adds=sum(t["layers"] > 1 for t in b.done),
        fees=fsum(x["fee"] for x in b.fills),
        firstpnl=fsum(x["first"] for x in b.done),
        addpnl=fsum(x["adds"] for x in b.done),
        offered=sum(x["offered"] for x in b.daily),
        rejected=sum(x["rejected"] for x in b.daily),
    )
    days = v.days[120:]
    performance, nav, _ = merge(key, [account], days)
    if scene == "normal" and key in old:
        assert np.array_equal(nav, old[key])
    heat = np.array([r["heat"] for r in b.daily])
    weights = np.array([r["peak"] for r in b.daily])
    assert performance["peak"] == weights.max()
    turnover = (
        fsum(
            x["qty"]
            * x["price"]
            / (nav[v.ix[x["day"]] - 121] if v.ix[x["day"]] > 120 else INITIAL)
            for x in b.fills
        )
        * 252
        / len(days)
    )
    values = [q for d in b.lines for q in d.values()]
    breached = sum(
        any(amount > r["nav"] * limits[s] for s, amount in marks.items())
        for r, marks, limits in zip(b.daily, b.marked, b.lines, strict=True)
    )
    stats = dict(
        capavg=np.mean(values),
        capmin=min(values),
        capmax=max(values),
        align_cuts=b.align_cuts,
        align_skips=b.align_skips,
        **diagnose(b, v, signals),
        heat=heat.mean(),
        heat95=np.quantile(heat, 0.95),
        heatmax=heat.max(),
        peak95=np.quantile(weights, 0.95),
        breach=int(sum(heat > p["budget"])) if p["budget"] else 0,
        above6=int(sum(heat > 0.06)),
        above8=int(sum(heat > 0.08)),
        capdays=breached,
        over25=int(sum(weights > 0.25)),
        over30=int(sum(weights > 0.30)),
        unfilled=b.unfilled,
        turnover=turnover,
        **analyze(b, v),
    )
    return (
        dict(
            scenario=scene,
            **meta,
            excluded="|".join(drop),
            **performance,
            **stats,
        ),
        dict(scenario=scene, strategy=key, **check),
        compact(b),
        nav,
        heat,
        weights,
    )


def worker(env):
    global shared
    shared = env


def one(args):
    scene, key, meta = args
    drop = ("600938.SSE", "600025.SSE", "601669.SSE") if scene == "common" else ()
    out = StringIO()
    result = trial(shared, key, meta, scene, drop, csv.writer(out))
    return result, out.getvalue()


def batch(root, data):
    design = grid()
    chosen = {}
    env = inputs(root, data, design)
    with get_context("fork").Pool(2, initializer=worker, initargs=(env,)) as workers:
        for stage in ("normal", "stress"):
            if stage == "normal":
                jobs = [(stage, k, p) for k, p in design.items()]
            else:
                jobs = [
                    (scene, k, design[k])
                    for scene in ("double", "common", "pool", "tw8", "reverse", "trend")
                    for k in chosen
                ]
            rows = []
            auditlog = []
            navs = {}
            risk = {}
            positions = {}
            effects = []
            with lzma.open(
                root / (stage + "_orders.csv.xz"), "xt", preset=2, newline=""
            ) as f:
                csv.writer(f).writerow(
                    "scenario strategy day symbol entry signal side layer qty price reason".split()
                )
                for i, ((x, a, snap, nav, heat, peak), fills) in enumerate(
                    workers.imap(one, jobs), 1
                ):
                    key = x["strategy"]
                    f.write(fills)
                    rows.append(x)
                    auditlog.append(a)
                    token = x["scenario"] + "_" + key
                    navs[token] = nav
                    positions[token] = snap
                    if stage == "normal":
                        risk[key] = np.round(np.array([heat, peak]) * 10000).astype(
                            "uint16"
                        )
                    if i % 10 == 0 or i == len(jobs):
                        print(stage, i, len(jobs), key, flush=True)
            for x in rows:
                scene = x["scenario"]
                key = x["strategy"]
                token = scene + "_" + key
                for target in dict.fromkeys([rootkey(x), fixed(x), raw(x)]):
                    if scene + "_" + target in positions:
                        effects.append(
                            dict(
                                scenario=scene,
                                strategy=key,
                                reference=target,
                                **compare(
                                    positions[scene + "_" + target], positions[token]
                                ),
                            )
                        )
            write(root / (stage + ".csv"), rows)
            write(root / (stage + "_audit.csv"), auditlog)
            write(root / (stage + "_attribution.csv"), effects)
            with (root / (stage + "_nav.npz")).open("xb") as of:
                np.savez_compressed(of, **navs)
            if stage == "normal":
                with (root / "risk_bp.npz").open("xb") as of:
                    np.savez_compressed(of, **risk)
                assert len(rows) == len(navs) == 184
                write(
                    root / "controls.csv",
                    [
                        dict(strategy=k, days=len(nav0), max_error=0)
                        for k, nav0 in env[-1].items()
                    ],
                )
                chosen = stress_set(rows)
                write(
                    root / "chosen.csv",
                    [dict(strategy=k, why="|".join(why)) for k, why in chosen.items()],
                )
                print("selected", len(chosen), flush=True)
            else:
                assert len(rows) == len(navs) == 6 * len(chosen)
            print(
                "checked",
                stage,
                len(auditlog),
                max(r["max_error"] for r in auditlog),
                flush=True,
            )


if __name__ == "__main__":
    batch(*map(Path, sys.argv[1:]))
