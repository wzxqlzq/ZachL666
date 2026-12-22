"""Evaluate the additional locked families independently, with overlap checks."""

import sys
from pathlib import Path
import numpy as np
from .base import read, write, load, dump, seal, guard
from .lock import CASES, CURRENT, combine, summarize, truncate, pick
from .evaluate import paired, correlation


def overlap():
    keys = {}
    for p in ("ref", "D", "F"):
        s = "step_" + p + "_"
        keys["low_" + p + "_R100"] = s + "FST00"
        for k, b in (
            ("00_N110", "NT00"),
            ("10_N110", "N"),
            ("10_G101001", "F05"),
            ("10_G111101", "L05"),
        ):
            keys["split_" + p + "_" + k] = s + b
        for t in ("F10", "U10"):
            keys["pursuit_" + p + "_" + t] = s + t
    for n in (1, 2):
        keys[f"profit_wide_{n}_plain"] = f"atr_main_{n}_plain"
    return keys


def check_overlap(a, b):
    for k, src in overlap().items():
        for v, w in zip(a[k], b[src], strict=True):
            assert np.array_equal(v, w), (k, src, np.max(abs(v - w)))


def as_map(rows):
    return {(x["strategy"], x["mode"]): x for x in rows}


def run(root, ref, ev, lock, fit, test, oldfit, steps, oldtest):
    guard(root, ref)
    pins = load(ev / "pins.json")
    for folder in (oldfit, steps, oldtest):
        assert seal(folder) == pins[folder.name]
    d, a, jobs, fg = combine([fit])
    assert fg == load(lock / "pins.json")
    assert load(test / "lock.json") == dict(lock=lock.name, sha256=seal(lock))
    e, b, jobs2, tg = combine([test])
    assert jobs == jobs2 == load(lock / "jobs.json")
    assert len(jobs) == 548 and len(d) == 2229 and len(e) == 1633
    td, old, _, _ = combine([oldfit, steps])
    assert td[: len(d)] == d and td[len(d)] == e[0]
    original = truncate(td, old, "2020")
    check_overlap(a, original)
    _, base = summarize(original)
    del old, original
    sd, control, _, _ = combine([oldtest])
    assert sd == e
    check_overlap(b, control)
    fx, fi = summarize(a)
    tx, ti = summarize(b)
    tf = as_map(fx)
    tt = as_map(tx)
    assert all(
        all(str(r[k]) == x[k] for k in r)
        for r, x in zip(fx, read(lock / "scores.csv"), strict=True)
    )
    locked = read(lock / "locked.csv")
    assert len(locked) == 14
    board = []
    for k, s in jobs.items():
        p = s.get("steps", {})
        for mode in CASES:
            i, o = tf[k, mode], tt[k, mode]
            board.append(
                dict(
                    group=s["family"],
                    strategy=k,
                    mode=mode,
                    chosen=k
                    == next(x["winner"] for x in locked if x["group"] == s["family"]),
                    train_ok=fi[k]["worst"] <= 0.3,
                    test_ok=ti[k]["worst"] <= 0.3,
                    **{
                        "train_" + m: i[m]
                        for m in ("sharpe", "dd", "cagr", "total", "vol")
                    },
                    **{
                        "test_" + m: o[m]
                        for m in ("sharpe", "dd", "cagr", "total", "vol")
                    },
                    risk="/".join(f"{v:.3%}" for v in p.get("risks", [])),
                    cap="/".join(f"{v:.1%}" for v in p.get("caps", [])),
                    stop="/".join(
                        f"{v:g}" for v in p.get("stops", [s.get("initial", 2)])
                    ),
                    trail=p.get("trail", 0.12),
                    step=p.get("step") if len(p.get("caps", [])) > 1 else None,
                    layered=p.get("layered"),
                    pool=s["pool"],
                )
            )
    write(root / "extra.csv", board)
    pairs = list(
        dict.fromkeys(
            (r["winner"], x)
            for r in locked
            if r["winner"]
            for x in (r["baseline"], CURRENT)
        )
    )
    ci = paired(dict(b, **{CURRENT: control[CURRENT]}), pairs)
    write(
        root / "ci.csv",
        [dict(candidate=k, baseline=t, mode=m, **v) for (k, t, m), v in ci.items()],
    )
    out = []
    for r in locked:
        keys = [k for k in jobs if jobs[k]["family"] == r["group"]]
        k, n = pick(fi, keys)
        assert (k, n, len(keys)) == (r["winner"], int(r["passed"]), int(r["count"]))
        c = r["baseline"]
        out.append(
            dict(
                **r,
                train_s=fi[k]["score"] if k else None,
                train_dd=fi[k]["worst"] if k else None,
                test_s=ti[k]["score"] if k else None,
                test_dd=ti[k]["worst"] if k else None,
                base_test_s=ti[c]["score"],
                base_test_dd=ti[c]["worst"],
                better=bool(
                    k
                    and ti[k]["worst"] <= 0.3
                    and all(ci[k, c, mode]["delta"] > 1e-10 for mode in CASES)
                )
                if k
                else None,
                current=bool(
                    k
                    and ti[k]["worst"] <= 0.3
                    and all(ci[k, CURRENT, mode]["delta"] > 1e-10 for mode in CASES)
                )
                if k
                else None,
                retained=sum(
                    fi[t]["worst"] <= 0.3 and ti[t]["worst"] <= 0.3 for t in keys
                ),
                rho=correlation(
                    [fi[t]["score"] for t in keys], [ti[t]["score"] for t in keys]
                ),
            )
        )
    write(root / "groups.csv", out)
    dump(root / "groups.json", out)
    comparison = []
    for k in jobs:
        if not k.startswith("split_") or "_G" not in k:
            continue
        name, g = k.rsplit("_", 1)
        c = name + "_N" + g[1::2]
        for field in ("caps", "risks", "stops"):
            assert jobs[k]["steps"][field][0] == jobs[c]["steps"][field][0]
        for m in CASES:
            comparison.append(
                dict(
                    strategy=k,
                    base=c,
                    mode=m,
                    group=name,
                    train_gain=tf[k, m]["sharpe"] - tf[c, m]["sharpe"],
                    test_gain=tt[k, m]["sharpe"] - tt[c, m]["sharpe"],
                    train_dd_delta=tf[k, m]["dd"] - tf[c, m]["dd"],
                    test_dd_delta=tt[k, m]["dd"] - tt[c, m]["dd"],
                )
            )
    assert len(comparison) == 768
    write(root / "add_vs_same_entry.csv", comparison)
    wins = {}
    for r in comparison:
        wins.setdefault(r["strategy"], []).extend([r["train_gain"], r["test_gain"]])
    allq = {v["token"] for k, v in base.items() if not k.startswith("atr_small_")}
    extra_tokens = {v["token"] for v in fi.values()}
    _, historical = summarize(control)
    primary = as_map(read(ev / "all.csv"))
    combined = {}
    for stage, src, late, full in (
        ("main", base, historical, primary),
        ("extra", fi, ti, tt),
    ):
        for k in sorted(src):
            if k.startswith("atr_small_"):
                continue
            gains = [
                float(full[k, m]["test_sharpe" if stage == "main" else "sharpe"])
                - float(primary[CURRENT, m]["test_sharpe"])
                for m in CASES
            ]
            combined.setdefault(
                src[k]["token"],
                dict(
                    stage=stage,
                    strategy=k,
                    train_score=src[k]["score"],
                    test_score=late[k]["score"],
                    train_dd=src[k]["worst"],
                    test_dd=late[k]["worst"],
                    both_ok=src[k]["worst"] <= 0.30 and late[k]["worst"] <= 0.30,
                    auction_delta=gains[0],
                    guard02_delta=gains[1],
                    beat=min(gains) > 1e-10,
                ),
            )
    assert len(combined) == len(allq | extra_tokens)
    write(root / "combined.csv", list(combined.values()))
    stats = dict(
        base_unique=len(allq),
        append_unique=len(extra_tokens),
        total_unique=len(allq | extra_tokens),
        all_passed=sum(i["train_dd"] <= 0.30 for i in combined.values()),
        all_both=sum(i["both_ok"] for i in combined.values()),
        all_beat=sum(i["both_ok"] and i["beat"] for i in combined.values()),
        median_gain_train=np.median([min(x[0], x[2]) for x in wins.values()]),
        median_gain_test=np.median([min(x[1], x[3]) for x in wins.values()]),
        overlap=len(overlap()),
        extra_eligible=sum(s["worst"] <= 0.3 for s in fi.values()),
        groups=sum(bool(r["winner"]) for r in out),
        improved=sum(bool(r["better"]) for r in out),
        beat_current=sum(bool(r["current"]) for r in out),
        train_add=sum(min(x[0], x[2]) > 1e-10 for x in wins.values()),
        test_add=sum(min(x[1], x[3]) > 1e-10 for x in wins.values()),
        both_add=sum(min(x) > 1e-10 for x in wins.values()),
        both_add_safe=sum(
            min(x) > 1e-10 and fi[k]["worst"] <= 0.30 and ti[k]["worst"] <= 0.30
            for k, x in wins.items()
        ),
        safe_both=sum(fi[k]["worst"] <= 0.3 and ti[k]["worst"] <= 0.3 for k in jobs),
    )
    dump(root / "summary.json", stats)
    dump(root / "pins.json", {**fg, **tg, lock.name: seal(lock), ev.name: seal(ev)})
    print(stats)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
