import sys
import gc
import time
import json
import hashlib
from pathlib import Path
from multiprocessing import get_context
import numpy as np
from .base import read, write, load, dump, guard, REF
from .market import init, MAIN

CASES = ("auction", "guard02")
ENV = {}


def specs():
    tasks = {}
    for name, x in load(REF / "weekly/spec.json").items():
        for pool in ["CSI", "F300"]:
            tasks[pool + "_" + name] = dict(
                pool=pool + "_" + x["ranking"],
                policy=dict(x["policy"], risks=[x["risk"]]),
                w=x["window"],
                n=x["length"],
                stop=x["stop"],
            )
    for name, (pool, pol) in load(REF / "weekly/mapping.json")["plans"].items():
        tasks["old_" + name] = dict(
            pool={"B": "CSI_ref", "D": "CSI_D", "F": "CSI_F"}[pool],
            policy=pol,
            w=55,
            n=20,
            stop=2.0,
        )
    for size in ("main", "small"):
        for initial in (2, 1):
            for kind in (
                "plain",
                "raw",
                "both",
                "lock",
                "layer",
                "covered",
                "cost",
                "target_raw",
                "target_both",
                "target_lock",
                "target_layer",
            ):
                tasks[f"atr_{size}_{initial}_{kind}"] = dict(
                    pool="CSI_n8", size=size, initial=initial, kind=kind
                )
    return tasks


def perf(nav):
    r = np.diff(nav) / nav[:-1]
    sigma = r.std(ddof=1)
    return dict(
        total=nav[-1] / nav[0] - 1,
        cagr=(nav[-1] / nav[0]) ** (252 / len(r)) - 1,
        sharpe=r.mean() / sigma * np.sqrt(252) if sigma else 0.0,
        dd=1 - min(nav / np.maximum.accumulate(nav)),
        vol=sigma * np.sqrt(252),
    )


def one(key):
    m = ENV["m"]
    spec = ENV["jobs"][key]
    w, n, scale = spec.get("w", 55), spec.get("n", 20), spec.get("stop", 2.0) / 2
    v = m.v
    v.ready = m.ready[w]
    v.levels = lambda s, i: (*m.level(s, i, w, n)[:2], m.level(s, i, w, n)[2] * scale)
    out = {}
    for mode, x in m.p.executions("CN").items():
        if "steps" in spec:
            from ..strategies.steps import create

            b = create(m, spec, x)
        elif "kind" in spec:
            m.Profit.require_target = spec["kind"].startswith("target_")
            b = m.Profit(
                m,
                x,
                spec["initial"],
                spec["kind"].removeprefix("target_"),
                spec["size"],
                m.first,
            )
            b.schedule = m.schedule
        else:
            b = m.Single(m, x, spec["policy"], m.pools[spec["pool"]])
        b.run(m.cal)
        initial = b.p["initial"]
        chk = m.p.audit(v, b.daily, b.orders, m.schedule, initial=initial)
        assert not b.frozen and chk["max_error"] < 1e-5
        nav = np.asarray([initial] + [z["nav"] for z in b.daily])
        assert (
            len(nav) == len(m.days) + 1
            and abs(sum(z["net"] for z in b.done) - (nav[-1] - initial)) < 1e-4
        )
        assert all(
            z["signal"] < z["day"]
            and (not z["qty"] or z["price"] == v.px[z["symbol"]][v.ix[z["day"]], 0])
            for z in b.orders
        )
        out[mode] = (
            nav,
            dict(
                fills=chk["fills"],
                actions=chk["actions"],
                conversions=len(b.conversions),
                max_error=chk["max_error"],
                adds=sum(int(z["reason"] == "add" and z["qty"] > 0) for z in b.orders),
                proxy=sum(
                    e["source"] == "proxy"
                    and i > 120
                    and s in b.daily[i - 121]["holdings"]
                    for s, d in v.events.items()
                    for i, e in d.items()
                    if i >= 120
                ),
                sig=hashlib.sha256(nav.tobytes()).hexdigest(),
            ),
        )
    return key, out


def safe(key):
    import traceback

    try:
        return one(key)
    except Exception:
        return key, traceback.format_exc()


def run(root, ref, data, early, extra, stage, group="core", names=None):
    guard(root, ref)
    bounds = {
        "verify": ("2017-01-03", "2026-09-24"),
        "fit": ("2010-11-08", "2020-12-31"),
        "extra_fit": ("2010-11-08", "2019-12-31"),
        "test": ("2020-01-02", "2026-09-24"),
        "check": ("2010-11-08", "2020-12-31"),
        "late": ("2021-01-04", "2026-09-24"),
        "early": ("2010-07-05", "2019-12-31"),
        "last": ("2020-01-02", "2026-12-21"),
    }
    m = init(data, early, extra, *bounds[stage])
    jobs = specs()
    if group == "extra":
        from .appendix import designs

        jobs = designs()
    if group in ("steps", "full"):
        from ..strategies.steps import designs

        jobs = designs() if group == "steps" else {**jobs, **designs()}
    if stage in ("test", "late", "early", "last"):
        from .base import seal

        locked = Path(names)
        backup = load(locked / "jobs.json")
        assert group in ("full", "extra") and jobs == backup
        dump(root / "lock.json", {"lock": locked.name, "sha256": seal(locked)})
        names = None if stage == "test" else locked / (stage + ".json")
    if names:
        keys = load(names)
        jobs = {k: jobs[k] for k in keys}
    if stage in ("verify", "check"):
        jobs = {
            k: v
            for k, v in jobs.items()
            if k
            in [
                "CSI_" + MAIN,
                "F300_" + MAIN,
                "CSI_" + MAIN + "_n8",
                "CSI_22N-25-FR",
                "F300_24A-25-FR",
                "atr_main_2_raw",
                "atr_main_2_plain",
                "atr_small_1_both",
                "atr_main_2_cost",
                "CSI_30A-26-VH_break45",
                "CSI_30A-26-VH_stop175",
                "F300_22N-25-FR_atr15",
            ]
        }
    if stage == "verify":
        archived = np.load(ref / "weekly/curves.npz")
        nearby = np.load(ref / "nearby/curves.npz")
        expected = read(ref / "live/curves.csv")
    ENV.update(m=m, jobs=jobs)
    aliases = {}
    seen = {}
    for k, s in jobs.items():
        aliases[k] = seen.setdefault(json.dumps(s, sort_keys=True), k)
    unique = list(seen.values())
    print("work", stage, len(jobs), len(unique), len(m.days), len(m.v.px))
    dump(root / "jobs.json", jobs)
    dump(root / "alias.json", aliases)
    dump(root / "days.json", m.days)
    gc.collect()
    gc.freeze()
    start = time.monotonic()
    rows = []
    paths = {}
    memo = {}
    errors = {}
    with get_context("fork").Pool(1 if group == "steps" or names else 2) as workers:
        for idx, (k, out) in enumerate(workers.imap(safe, unique, chunksize=1)):
            if isinstance(out, str):
                print("ERROR", k, out[-900:])
                errors[k] = out
                if len(errors) >= 6 and idx < 10:
                    break
                continue
            for mode, (nav, info) in out.items():
                memo[k, mode] = info
                paths[k + "__" + mode] = nav
                if stage == "verify":
                    if k.startswith(("CSI_", "F300_")):
                        tag = "base_0_" + k + "_" + mode
                        z = archived[tag] if tag in archived else nearby[tag]
                        assert np.array_equal(nav, z), (k, mode, nav.shape, z.shape)
                    if k in ("atr_main_2_plain", "CSI_" + MAIN + "_n8"):
                        assert np.array_equal(
                            nav[1:], [float(r[mode]) for r in expected[: len(nav) - 1]]
                        )
            if idx % 10 == 0 or len(unique) < 20:
                print(idx, k, round(time.monotonic() - start, 1))
    dump(root / "errors.json", errors)
    for k, source in aliases.items():
        if (source, CASES[0]) not in memo:
            continue
        for mode in CASES:
            nav = paths[source + "__" + mode]
            info = memo[source, mode]
            rows.append(dict(strategy=k, case=mode, variant=stage, **perf(nav), **info))
    if rows:
        write(root / "accounts.csv", rows)
    np.savez_compressed(root / "curves.npz", **paths)
    assert not errors and m.p.validate_pairs(rows, jobs.keys()) == {stage}
    print("finished", len(rows), max(r["max_error"] for r in rows))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:6]), *sys.argv[6:])
