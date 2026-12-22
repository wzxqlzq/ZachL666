"""Post-search sensitivity to the exit width and the capital ceiling."""

import json
import sys
import shutil
import gzip
from collections import defaultdict
from pathlib import Path
from datetime import date, timedelta
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.pursuit import REFS, merge, writer
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.replay import ROOT, CODE, PIT_SHA
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.drawdown import INITIAL, read, write
from studies.cn_cross.validation.refill import Inputs
from studies.cn_cross.validation.pursuit_audit import audit
from studies.cn_cross.strategies.pursuit import PLANS, policy
from math import fsum
from studies.cn_cross.strategies.pursuit import AccountBook
from studies.cn_cross.validation.metrics import sharpe
from studies.cn_cross.validation.pyramid_stats import resample
from vnpy_research.config import parse_config
from vnpy_research.data import History
from vnpy_research.data.actions import load_actions
from vnpy_research.reporting import write_json

PIN28 = "a8d12f0eff302e0638ddeb3e9580be880a0f2e00f7fa72398d788e6cd63605c6"
LOCAL = {name: PLANS[name] for name in ["FS", "N", "F05", "F10", "F15", "F20"]}
LOCAL.update({f"C{c}R100": policy(c / 100, 0.01) for c in (18, 20, 22, 25, 30)})
PROBE = {
    f"{m}T{t}": dict(p, trail=t / 100) for t in [11, 12, 13] for m, p in LOCAL.items()
}


def prepare(root, data):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    src = ROOT / "028"
    sig, files = seal(src)
    assert sig == PIN28
    assert (
        verify("cn_cross")
        == json.loads((root / "run.json").read_bytes())["references"]
        == json.loads((src / "run.json").read_bytes())["references"]
    )
    assert digest(data / "manifest.json") == PIT_SHA
    for f in [
        "strategies/pursuit.py",
        "validation/pursuit_audit.py",
        "experiments/pursuit.py",
    ]:
        assert digest(CODE / f) == files["source/" + f]
    for folder in ("experiments", "strategies", "validation", "references"):
        shutil.copytree(
            CODE / folder,
            root / "source" / folder,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    write_json(root / "parent.json", dict(run="028", pin=sig, files=files))
    prior = root / "prior"
    prior.mkdir()
    for name, h in files.items():
        if name.startswith("source/") or name == "bars.npy":
            continue
        target = prior / name
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as stream, (src / name).open("rb") as f:
            shutil.copyfileobj(f, stream)
        assert digest(target) == h
    raw = json.loads((src / "design.json").read_bytes())["config"]
    write_json(
        root / "design.json",
        dict(
            parent=sig,
            pools=REFS,
            policies=PROBE,
            config=raw,
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
            plan=digest(root / "plan.md"),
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
    return h, v, calendar


def near_sleeve(env, k, m, n, tickets, checks, scene="normal", drop=(), double=False):
    h, v, calendar = env
    rate = 0.001 if double else 0.0005
    policy = dict(PROBE[m], initial=INITIAL / n, fee=rate, slip=rate)
    pool = v.pools[REFS[k]]
    if drop:
        pool = [x.difference(drop) for x in pool]
    assert abs(n * policy["initial"] - INITIAL) < 1e-6
    b = AccountBook(h, v, policy, pool).run(calendar)
    result = audit(v, k, policy, pool, b.daily, b.fills)
    assert not result["actual_over"]
    checks.append(
        dict(
            scene=scene,
            case=k,
            mode=m,
            n=n,
            removed="|".join(drop),
            cost=rate,
            **result,
        )
    )
    profit = defaultdict(float)
    for x in b.done:
        profit[x["symbol"]] += x["net"]
    assert not set(profit).intersection(drop)
    for x in b.fills:
        tickets.writerow(
            [
                scene,
                k,
                m,
                n,
                x["day"],
                x["symbol"],
                x["layer"],
                x["side"],
                x["qty"],
                x["price"],
                x["signal"],
                x["reason"],
            ]
        )
    return dict(
        nav=np.array([x["nav"] for x in b.daily]),
        marked=b.marked,
        pnl=profit,
        entries=len(b.done),
        adds=sum(x["layers"] > 1 for x in b.done),
        fees=fsum(x["fee"] for x in b.fills),
        firstpnl=fsum(x["first"] for x in b.done),
        addpnl=fsum(x["adds"] for x in b.done),
        offered=sum(x["offered"] for x in b.daily),
        rejected=sum(x["rejected"] for x in b.daily),
    )


def run(root, data):
    with exclusive():
        env = prepare(root, data)
    days = env[1].days[120:]
    base = {x["strategy"]: x for x in read(root / "prior/search/scores.csv")}
    checks = []
    rows = []
    stress = []
    matched = []
    tracks = {}
    charts = []
    gaps = []
    dest = root / "daily"
    dest.mkdir()
    with gzip.open(root / "fills.csv.gz", "xt", newline="", compresslevel=2) as f:
        w = writer(f)

        def trial(key, scene, excluded=()):
            k, m = key.split("_")
            # Isolated policy map. The historical module's other globals are unchanged.
            with exclusive():
                entry = near_sleeve(
                    env,
                    k,
                    m,
                    1,
                    w,
                    checks,
                    key + "_" + scene,
                    excluded,
                    scene == "double",
                )
                details, nav, _ = merge(key, [entry], days)
            if scene == "normal":
                np.savez_compressed(dest / (key + ".npz"), nav=nav)
                if key in base:
                    with np.load(root / "prior/search/daily" / (key + ".npz")) as old:
                        assert np.array_equal(nav, old["nav"])
                    matched.append(dict(strategy=key, days=len(nav), max_error=0))
                tracks[key] = np.diff(np.r_[INITIAL, nav]) / np.r_[INITIAL, nav[:-1]]
            return dict(scenario=scene, excluded="|".join(excluded), **details)

        for k in ["B", "D"]:
            for m in PROBE:
                rows.append(trial(k + "_" + m, "normal"))
            print(k, len(rows), len(matched), flush=True)
        assert len(matched) == 6 and len(rows) == 66
        write(root / "controls.csv", matched)
        write(root / "scores.csv", rows)
        eligible = sorted(
            (r for r in rows if r["eligible"]), key=lambda r: -r["sharpe"]
        )
        chosen = [r["strategy"] for r in eligible[:5]]
        for k in "BD":
            subset = [
                x["strategy"]
                for x in eligible
                if x["strategy"].startswith(k + "_") and "_FS" not in x["strategy"]
            ]
            chosen.extend(
                [
                    subset[0],
                    next(key for key in subset if key[2] == "F"),
                    next(
                        key
                        for key in subset
                        if sum(PROBE[key[2:]]["caps"]) <= 0.2000000001
                    ),
                ]
            )
        chosen.extend(["B_FST12", "B_F10T12", "B_NT12"])
        ix = {x["strategy"]: x for x in rows}
        for key in dict.fromkeys(chosen):
            item = ix[key]
            top = item["top3"].split("|")
            stress.append(item)
            for scenario, removed in [
                ("double", []),
                ("drop1", top[:1]),
                ("drop3", top),
            ]:
                stress.append(trial(key, scenario, removed))
            print(key, len(stress), flush=True)
    assert len(checks) == len(rows) + 3 * len(set(chosen))
    write(root / "stress.csv", stress)
    write(root / "audit.csv", checks)

    for k in "BD":
        for m in LOCAL:
            ids = [f"{k}_{m}T{t}" for t in (11, 12, 13)]
            r = [ix[x] for x in ids]
            charts.append(
                dict(
                    case=k,
                    rule=m,
                    **{
                        f"{f}{i}": x[f]
                        for x, i in zip(r, (11, 12, 13), strict=True)
                        for f in ("sharpe", "annual", "drawdown", "post_sharpe")
                    },
                    minimum=min(x["sharpe"] for x in r),
                    worst=min(x["drawdown"] for x in r),
                )
            )
    write(root / "near.csv", charts)
    with exclusive():
        samples = dict(
            zip(
                tracks,
                resample(np.column_stack(list(tracks.values())), 60),
                strict=True,
            )
        )
    for k in "BD":
        for t in (11, 12, 13):
            for item in LOCAL:
                trialid = f"{k}_{item}T{t}"
                for reference in [f"{k}_NT{t}", f"{k}_FST{t}"]:
                    if trialid == reference:
                        continue
                    low, high = np.quantile(
                        samples[trialid] - samples[reference], [0.025, 0.975]
                    )
                    gaps.append(
                        dict(
                            strategy=trialid,
                            reference=reference,
                            delta=sharpe(tracks[trialid]) - sharpe(tracks[reference]),
                            low=low,
                            high=high,
                        )
                    )
    write(root / "intervals.csv", gaps)
    print(len(gaps), len(checks))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
