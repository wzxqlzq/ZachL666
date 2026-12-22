"""Reconcile still missing benefits against frozen delisted-company reports."""

import sys
from pathlib import Path
from studies.manage import digest
from .cn_actions import PIN8
from .cn_events import _event, _difference, TOLERANCE
from .common import guard, read, write, dump, load, seal, PIT_SHA, ROOT

RAW9 = "b12be3c2dc86257e3fb1d030989d35fe23ce5240702940c43d4328597684257b"


def supplement(change, d):
    s, ex = change["symbol"], change["ex"]
    assert d["symbol"] == "CN:" + s.split(".")[1] + ":" + s[:6]
    matches = [
        x
        for x in d.get("bonus", [])
        if len(x) >= 8 and x[4] == "实施" and x[5] == ex and x[0] <= x[6] < ex
    ]
    if len(matches) != 1:
        return
    row = matches[0]
    listing = row[7] if row[7] not in ("--", "") else ""
    r = dict(
        record=row[6],
        cash=float(row[3]) / 10,
        bonus=float(row[1]) / 10,
        transfer=float(row[2]) / 10,
        listing=listing,
        source="Sina_supplement",
    )
    a, e = _event((s, ex), change["multiplier"], r)
    if _difference(a, change) <= TOLERANCE:
        return e


def run(root, src, ref, data, prev, folder):
    guard(root)
    assert (
        seal(src) == PIN8
        and seal(prev) == RAW9
        and ref.resolve() == (ROOT / "reference").resolve()
        and digest(data / "manifest.json") == PIT_SHA
    )
    days = load(src / "catalog.json")["days"]
    sessions = days[:120] + [r["day"] for r in read(data / "CN_sessions.csv")]
    assert sessions[: len(days)] == days
    changes = {
        (r["symbol"], r["ex"]): r for r in read(ref / "cn_events_v1/changes.csv")
    }
    events = read(prev / "cn_actions.csv")
    audit = load(prev / "cn_event_audit.json")
    hashes, other, added = {}, [], []
    for r in load(prev / "gaps.json"):
        s = r["symbol"]
        f = folder / (s[:6] + ".json")
        ev = None
        if f.is_file():
            hashes[f.name] = digest(f)
            ev = supplement(changes[s, r["ex"]], load(f))
        if ev:
            added.append(ev)
        else:
            other.append(r)
    audit.update(supplement=hashes, additional=len(added), remaining=len(other))
    dump(root / "cn_event_audit.json", audit)
    dump(root / "gaps.json", other)
    dump(root / "diff.json", load(prev / "diff.json"))
    write(root / "added.csv", added)
    events = sorted(events + added, key=lambda e: (e["symbol"], e["ex"]))
    write(root / "cn_actions.csv", events)
    for e in events:
        for field in ["payment", "listing"]:
            if field + "_proxy" in e["source"]:
                e[field] = sessions[sessions.index(e[field]) + 5]
    write(root / "delay.csv", events)
    print(
        "supplemented",
        len(added),
        "open",
        len(other),
        "sources",
        len(hashes),
        "events",
        len(events),
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
