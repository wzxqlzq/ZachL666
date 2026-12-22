"""Build the locked CSI300 universe and two series of ten-name baskets."""

import argparse
import csv
import json
import os
import sys
import shutil
from pathlib import Path
from datetime import date
from types import SimpleNamespace
from hashlib import sha256
import duckdb
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.replay import (
    Quotes,
    checked_schedule,
    REF,
    CODE,
    ROOT,
    PIT_SHA,
)
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.validation.refill import Inputs
from vnpy_research.breadth import frozen_calendar, project, MANIFEST_SHA256
from vnpy_research.config import parse_config
from .replay import terms, REFS, write_json

PIN62 = "c48973bdd7116a0c5b6fbe52d9beeb999f290690c7d271e73e2a7444e8635119"
RANK = "bf7b9a2ece670bf4f0ef2be72930e30cdb273d6f29f66c0b5b162bbd791ee2bc"


def config():
    p = argparse.ArgumentParser()
    p.add_argument("--market", required=True, choices=["CN"])
    for name in ("root", "data", "db", "sources", "random", "base"):
        p.add_argument("--" + name, required=True, type=Path)
    return p.parse_args()


def match(old, allowed, rank, keep, trial, d):
    names = sorted(
        old & allowed,
        key=lambda s: sha256(f"pool-v1|{trial}|{d}|{s}".encode()).digest(),
    )
    held = names[:keep]
    new = [s for s in rank if s not in old]
    basket = (*held, *new[: 10 - len(held)])
    assert len(set(basket)) == len(basket) == 10 and set(basket) <= allowed
    assert len(set(basket) & old) == min(keep, len(names))
    return basket


def schedules(root, cal, path):
    control = checked_schedule(cal, read(REF / "cap_v1/selections.csv"))
    dates = [(d, p, set(pool)) for d, p, pool, refresh in cal if refresh]
    target = {}
    prev = set()
    for d, _p, _eligible in dates:
        current = set(control[d].symbols)
        target[d] = len(current & prev)
        prev = current
    rows = []

    def save(kind, trial, plan):
        seen = set()
        prev = set()
        common = missing = overlap = 0
        for d, _p, allowed in dates:
            basket = set(plan[d].symbols)
            assert len(basket) == 10 and basket <= allowed
            overlap += len(basket & set(control[d].symbols))
            same = len(prev & basket)
            if kind == "matched":
                assert target[d] >= same
                missing += target[d] - same
            common += same
            seen.update(basket)
            prev = basket
        rows.append(
            dict(
                group=kind,
                trial=trial,
                unique_names=len(seen),
                retention=common / 5090,
                overlap=overlap / 5100,
                shortfall=missing,
                midweek=len(plan) - 510,
            )
        )
        for d, x in sorted(plan.items()):
            w.writerow((kind, trial, str(d), ",".join(x.symbols)))

    with (
        (root / "schedules.csv").open("x", newline="") as out,
        path.open(encoding="utf-8-sig") as src,
    ):
        w = csv.writer(out)
        w.writerow(["group", "trial", "effective", "symbols"])
        save("original", 0, control)
        it = csv.DictReader(src)
        weekly = {d: a for d, p, a in dates}
        for trial in range(1, 101):
            raw = {}
            matched = {}
            prior = set()
            for d, p, pool, fresh in cal:
                if not fresh:
                    prior.intersection_update(pool)
                    continue
                r = next(it)
                assert (r["trial"], r["effective"], r["as_of"]) == (
                    str(trial),
                    str(d),
                    str(p),
                )
                rank = r["ranking"].split(",")
                allowed = weekly[d]
                assert len(rank) == len(set(rank)) == 50 and set(rank) <= allowed
                raw[d] = tuple(rank[:10])
                matched[d] = match(prior, allowed, rank, target[d], trial, d)
                prior = set(matched[d])
            assert matched[dates[0][0]] == raw[dates[0][0]]
            for label, s in [("weekly", raw), ("matched", matched)]:
                save(label, trial, project(cal, s, 10))
        assert next(it, None) is None
    assert len(rows) == 201
    write(root / "pools.csv", rows)
    write(
        root / "calendar.csv",
        [
            dict(effective=d, as_of=p, eligible=len(u), target=target[d])
            for d, p, u in dates
        ],
    )
    return rows


def raw_prices(root, data, days, names):
    idx = {date.fromisoformat(d): j for j, d in enumerate(days)}
    loc = {s: i for i, s in enumerate(names)}
    bars = np.lib.format.open_memmap(
        root / "bars.npy", mode="w+", dtype="float64", shape=(len(names), len(days), 5)
    )
    with duckdb.connect(
        config={
            "threads": 1,
            "memory_limit": "96MB",
            "temp_directory": os.environ["TMPDIR"],
        }
    ) as conn:
        c = conn.execute(
            """select symbol,d,o,h,l,c,v from read_parquet(?)
        where d between ? and ? and symbol in (select unnest(?))
        and quality not in ('suspended','quarantine','no_volume')""",
            [str(data / "CN.parquet"), min(idx), max(idx), names],
        )
        while batch := c.fetchmany(4096):
            for s, d, o, h, low, cl, v in batch:
                i, j = loc[s], idx[d]
                assert v > 0 and not bars[i, j, 4]
                bars[i, j] = round(o, 2), round(h, 2), round(low, 2), round(cl, 2), v
    bars.flush()
    return idx, {s: bars[i] for s, i in loc.items()}


def main(a):
    root = a.root
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert digest(a.random / "manifest.json") == MANIFEST_SHA256
    info = json.loads((a.random / "manifest.json").read_bytes())
    ranks = a.random / "CN_rankings.csv"
    assert digest(ranks) == info["files"][ranks.name] == RANK
    x = info["experiment"]
    assert (x["seed"], x["runs"], x["count"]) == (20261216, 100, 10)
    assert (
        digest(a.data / "manifest.json") == PIT_SHA
        and json.loads((a.data / "manifest.json").read_bytes()) == x["release"]
    )
    assert seal(ROOT / "062")[0] == PIN62
    design = json.loads((ROOT / "062/design.json").read_bytes())
    (market,) = parse_config(design["config"]).markets
    names = sorted(market.lots)
    assert (
        names == sorted(x["config"]["markets"]["CN"]["symbols"]) and len(names) == 636
    )
    assert {str(k): sorted(v) for k, v in market.membership.items()} == {
        k: sorted(v) for k, v in x["config"]["markets"]["CN"]["membership"].items()
    }
    assert (
        a.base.resolve() == (ROOT / "028").resolve()
        and seal(a.base)[0] == design["upstream"]
    )
    old = Inputs(a.base, a.data)
    for p in (Path(__file__), CODE / "ashare/pool_plan.md"):
        shutil.copyfile(p, root / p.name)
    print("frozen inputs verified", len(old.px), len(names))
    idx, px = raw_prices(root, a.data, old.days, names)
    for s in old.px:
        assert np.array_equal(old.px[s], px[s]), s
    print("all previous bars match")
    sessions = list(idx)[120:]
    assert list(map(str, sessions)) == [
        r["day"] for r in read(a.data / "CN_sessions.csv")
    ]
    h = SimpleNamespace(
        daily={s: Quotes(idx, px[s]) for s in names}, sessions=sessions, terminals={}
    )
    for r in read(a.data / "CN_securities.csv"):
        if r["end_exclusive"] and r["end_exclusive"] <= str(max(sessions)):
            d = max(min(sessions), date.fromisoformat(r["end_exclusive"]))
            h.terminals.setdefault(d, set()).add(r["symbol"])
    cal = frozen_calendar(market, h)
    rows = schedules(root, cal, ranks)
    print("checked all plans", rows[0], rows[1], rows[2])
    scope = SimpleNamespace(pools={REFS["B"]: [names]}, days=old.days, ix=old.ix, px=px)
    refs = terms(root, a.db, a.sources, a.data, scope).reference
    np.save(root / "reference.npy", np.stack([refs[s] for s in names]))
    src = json.loads((a.base / "inputs.json").read_bytes())
    src.update(symbols=names, bar_sha=digest(root / "bars.npy"))
    write_json(root / "inputs.json", src)
    write_json(
        root / "design.json",
        dict(
            argv=sys.argv,
            ranking=RANK,
            manifest=MANIFEST_SHA256,
            seed=x["seed"],
            old=len(old.px),
            universe=len(names),
            weeks=510,
            control=PIN62,
            upstream=design["upstream"],
            verified_ranks=51000,
            config=design["config"],
        ),
    )
    print("ready", len(idx), len(names))


if __name__ == "__main__":
    main(config())
