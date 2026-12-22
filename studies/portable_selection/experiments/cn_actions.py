"""Build mainland entitlements, audit all unadjusted price jumps and vary payment timing."""

import sys
from pathlib import Path
import numpy as np
from studies.manage import digest
from .common import guard, read, write, dump, load, seal, PIT_SHA, ROOT
from .cn_events import build

PIN8 = "4b5dff513f8c613e004575a06d45069bad3f0851b7bcf2ed30639102f349978b"


def run(root, src, ref, data, rights):
    guard(root)
    assert (
        seal(src) == PIN8
        and ref.resolve() == (ROOT / "reference").resolve()
        and digest(data / "manifest.json") == PIT_SHA
    )
    info = load(src / "catalog.json")
    days = info["days"]
    extra, need = info["extra"], set(info["need"])
    events, gaps = build(root, ref / "cn_events_v1", data, rights, days, extra)
    known = {(x["symbol"], x["ex"]): float(x["multiplier"]) for x in events + gaps}
    assert len(known) == len(events) + len(gaps)
    px = np.load(src / "quotes.npy", mmap_mode="r")
    diff = []
    for j, s in enumerate(extra):
        a = px[j]
        ids = np.flatnonzero(a[:, 4] > 0)
        for i, t in zip(ids[:-1], ids[1:], strict=True):
            c = a[i, 3]
            for h in range(i + 1, t + 1):
                c *= known.get((s, days[h]), 1)
            if abs(c - a[t, 5]) > 0.0001:
                diff.append(
                    dict(
                        symbol=s,
                        ex=days[t],
                        last=days[i],
                        prior=a[i, 3],
                        pred=c,
                        pc=a[t, 5],
                    )
                )
    official = [
        r
        for r in read(data / "cn_actions.csv")
        if r["symbol"] in need and days[0] <= r["ex"] <= days[-1]
    ]
    print(len(official), len(events), len(gaps), len(diff))
    dump(root / "gaps.json", gaps)
    dump(root / "diff.json", diff)
    write(root / "cn_actions.csv", official + events)
    sessions = days[:120] + [r["day"] for r in read(data / "CN_sessions.csv")]
    assert sessions[: len(days)] == days
    for e in events:
        for field in ["payment", "listing"]:
            if field + "_proxy" in e["source"]:
                e[field] = sessions[sessions.index(e[field]) + 5]
    write(root / "delay.csv", official + events)
    a = load(root / "cn_event_audit.json")
    print(
        {
            k: v if not isinstance(v, list) else len(v)
            for k, v in a.items()
            if k != "raw_sha256"
        }
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
