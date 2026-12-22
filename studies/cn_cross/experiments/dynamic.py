"""Paired CSI300 capital limits and stop-distance budgets on fixed account policies."""

from pathlib import Path
from math import fsum
from collections import defaultdict
from datetime import date, timedelta
import csv
import io
import json
import lzma
import shutil
import sys
import zipfile
import hashlib
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.pursuit import REFS, merge
from studies.cn_cross.experiments.pursuit_near import PIN28, PROBE
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.replay import CODE, ROOT, PIT_SHA
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.drawdown import INITIAL, read, write
from studies.cn_cross.validation.refill import Inputs
from studies.cn_cross.validation.dynamic_size import audit
from studies.cn_cross.validation.dynamic_selection import compact, compare
from studies.cn_cross.validation.dynamic_exit import analyze
from studies.cn_cross.strategies.dynamic import DynamicBook
from vnpy_research.config import parse_config
from vnpy_research.data import History
from vnpy_research.data.actions import load_actions
from vnpy_research.reporting import write_json

PIN29 = "bbaff3dc81dd21ea387a5f7adaffb25226e614b68727ebe317285566fc964a11"
BOOKS = {"S22": "C22R100T12", "S30": "C30R100T12", "P20": "F20T12"}


def grid():
    return {
        f"{k}_C{c:02}_{m}{r:02}": dict(base=k, cap=c, kind=m, limit=r)
        for k in BOOKS
        for c in (0, 20, 25, 30)
        for m in "NGA"
        for r in ((0,) if m == "N" else (4, 6, 8, 10))
    }


def null(k):
    return k + "_C00_N00"


def group(meta):
    return (
        ("both" if meta["cap"] else "risk")
        if meta["limit"]
        else ("cap" if meta["cap"] else "base")
    )


def prepare(root, data, design):
    assert (
        __debug__
        and root.resolve().parent == ROOT.resolve()
        and root.name.isdigit()
        and not root.is_symlink()
    )
    src = ROOT / "028"
    sig, _ = seal(src)
    assert sig == PIN28 and digest(data / "manifest.json") == PIT_SHA
    pack = ROOT / "029/CSI300_pursuit.zip"
    assert digest(pack) == PIN29
    old = {}
    with zipfile.ZipFile(pack) as z:
        assert (
            verify("cn_cross")
            == json.loads(z.read("run.json"))["references"]
            == json.loads((root / "run.json").read_bytes())["references"]
        )
        cfg29 = json.loads(z.read("design.json"))
        raw = cfg29["config"]
        assert cfg29["parent"] == sig and cfg29["pools"] == REFS
        for k, m in BOOKS.items():
            assert cfg29["policies"][m] == PROBE[m]
            with np.load(io.BytesIO(z.read("daily/B_" + m + ".npz"))) as a:
                old[k] = a["nav"]
        for f in (
            "strategies/pursuit.py",
            "strategies/front.py",
            "experiments/pursuit.py",
            "experiments/pursuit_near.py",
            "validation/refill.py",
            "validation/metrics.py",
            "validation/pyramid_stats.py",
        ):
            assert digest(CODE / f) == hashlib.sha256(z.read("source/" + f)).hexdigest()
    sources = {}
    for d in ("experiments", "validation", "strategies"):
        for f in (CODE / d).glob("*dynamic*"):
            out = root / "source" / d / f.name
            out.parent.mkdir(parents=True, exist_ok=True)
            assert not out.exists()
            shutil.copyfile(f, out)
            sources[d + "/" + f.name] = digest(out)
    write_json(
        root / "design.json",
        dict(
            parent=PIN29,
            upstream=PIN28,
            data=str(data),
            manifest=PIT_SHA,
            books=BOOKS,
            policies={k: PROBE[m] for k, m in BOOKS.items()},
            grid=design,
            config=raw,
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
            sources=sources,
        ),
    )
    cfg = parse_config(raw)
    market = cfg.markets[0]
    v = Inputs(src, data)
    v.ready = {s: np.cumsum(a[:, 4] > 0) > 55 for s, a in v.px.items()}
    sessions = {
        d: slots
        for d, slots in market.rules.sessions(
            cfg.start - timedelta(days=2 * cfg.warmup + 30), cfg.end
        ).items()
        if d >= cfg.start
    }
    assert list(map(str, sessions)) == v.days[120:]
    h = History(sessions=sessions, pit=True, daily_only=True, governed=True)
    h.actions = load_actions(
        data, set(v.px), date.fromisoformat(v.days[0]), max(sessions)
    )
    for row in read(data / "CN_securities.csv"):
        if row["end_exclusive"] and row["end_exclusive"] <= str(max(sessions)):
            d = max(date.fromisoformat(row["end_exclusive"]), min(sessions))
            h.terminals.setdefault(d, set()).add(row["symbol"])
    calendar = []
    seen = set()
    for i, d in enumerate(sessions, 120):
        for pool in v.pools.values():
            seen.update(pool[i])
        q = {
            s: tuple(map(float, (v.px[s][i, 0], v.px[s][i, 1], v.px[s][i, 3])))
            for s in seen
            if v.px[s][i, 4]
        }
        calendar.append((i, v.days[i], d, sessions[d][0].start, q))
    return h, v, calendar, old


def trial(env, key, meta, scene, drop, writer):
    h, v, calendar, old = env
    base = meta["base"]
    rate = 0.001 if scene == "double" else 0.0005
    p = dict(
        PROBE[BOOKS[base]],
        fee=rate,
        slip=rate,
        ceiling=meta["cap"] / 100,
        budget=meta["limit"] / 100,
        active=meta["kind"] == "A",
    )
    pool = v.pools[REFS["D" if scene == "pool" else "B"]]
    if drop:
        pool = [w.difference(drop) for w in pool]
    b = DynamicBook(h, v, p, pool).run(calendar)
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
    if scene == "normal" and key == null(base):
        assert np.array_equal(nav, old[base])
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
    stats = dict(
        heat=heat.mean(),
        heat95=np.quantile(heat, 0.95),
        heatmax=heat.max(),
        peak95=np.quantile(weights, 0.95),
        breach=int(sum(heat > p["budget"])) if p["budget"] else 0,
        above6=int(sum(heat > 0.06)),
        above8=int(sum(heat > 0.08)),
        capdays=int(sum(weights > p["ceiling"])) if p["ceiling"] else 0,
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
            group=group(meta),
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


def choose(rows):
    chosen = defaultdict(list)

    def first(part, why, prefix="", n=1):
        pool = [x for x in part if x[prefix + "drawdown"] >= -0.30]
        for x in sorted(pool, key=lambda x: (-x[prefix + "sharpe"], x["strategy"]))[:n]:
            chosen[x["strategy"]].append(why)

    first(rows, "top5", n=5)
    first(rows, "pre", prefix="pre_")
    for k in BOOKS:
        chosen[null(k)].append("base")
        for g in ("cap", "risk", "both"):
            first([x for x in rows if x["base"] == k and x["group"] == g], g)
    return chosen


def run(root, data):
    design = grid()
    with exclusive():
        env = prepare(root, data, design)
    days = env[1].days[120:]
    write_json(root / "days.json", days)
    rows = []
    checks = []
    effects = []
    stress = []
    base = {}
    ledger = {}
    navs = {}
    risks = {}
    with lzma.open(root / "fills.csv.xz", "xt", preset=2, newline="") as tape:
        writer = csv.writer(tape)
        writer.writerow(
            "scenario strategy day symbol entry signal side layer qty price reason".split()
        )

        def execute(key, scene="normal", drop=()):
            meta = design[key]
            row, check, hold, nav, heat, peak = trial(
                env, key, meta, scene, drop, writer
            )
            checks.append(check)
            navs[scene + "_" + key] = nav
            if scene == "normal":
                if key == null(meta["base"]):
                    base[meta["base"]] = hold
                ledger[key] = row
                effects.append(dict(strategy=key, **compare(base[meta["base"]], hold)))
                risks[key] = np.round(np.array([heat, peak]) * 10000).astype("uint16")
                rows.append(row)
            else:
                stress.append(row)

        for i, key in enumerate(design, 1):
            execute(key)
            if i % 9 == 0:
                print(i, key, flush=True)
        assert len(rows) == 108
        write(root / "normal.csv", rows)
        write(root / "selection.csv", effects)
        selected = choose(rows)
        write(
            root / "chosen.csv",
            [
                dict(strategy=k, why="|".join(why), drop=ledger[k]["top3"])
                for k, why in selected.items()
            ],
        )
        print("stress", list(selected), flush=True)
        for i, key in enumerate(selected, 1):
            for scene in ("double", "drop3", "pool"):
                execute(
                    key,
                    scene,
                    ledger[key]["top3"].split("|") if scene == "drop3" else (),
                )
            print(i, key, flush=True)
    write(root / "audit.csv", checks)
    write(root / "stress.csv", stress)
    assert len(checks) == 108 + 3 * len(selected)
    for name, info in (("nav", navs), ("risk_bp", risks)):
        with (root / (name + ".npz")).open("xb") as output:
            np.savez_compressed(output, **info)
    print(
        "verified accounts",
        len(checks),
        max(r["max_error"] for r in checks),
        flush=True,
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
