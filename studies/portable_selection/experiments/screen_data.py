"""Frozen mainland quotes and entitlements for a specific set of weekly screens."""

import os
import sys
from collections import defaultdict
from pathlib import Path

import duckdb
import numpy as np

from studies.manage import digest
from .cn_actions import PIN8
from .cn_complete import supplement
from .cn_events import build
from .common import DB_SHA, LIMIT, PIT_SHA, ROOT, dump, guard, load, read, seal, write
from .panel import SOURCE, raw

PICK_PIN = "e3f053637c627b5eb8069dbca78e8024f9c2847d32f41db122e61cab60310a72"
SIZE_PIN = "16e248efb30599f8b9c63deb49f283b8403e420e585371fc765b89e3f4cba87f"
LIST050 = "6867c15d27cd99ff6cf30185016c0cb837aad4c52075529ca6b67bbbdf3f9778"
LIST045 = "f9ccea33e89d40f5d1ffd6709ef9effcee09dcf41b443c9bbd9090c759d404a5"
LIST040 = "51eff4397b56b66a0c94be398fe95b9a8603dcd7edea3d6977ea3eb3b53f85ab"
LIST034 = "883d44abd3e6ad6a14b1cee92bf83bec732650d88a520e9457503e5f19da563e"


def auxiliary(db, study, frozen, extra, days):
    """Match 008 quotes[..., 4:7], reading only additional names from raw bars."""
    aux = np.zeros((len(extra), len(days), 3), dtype=np.float64)
    prev = np.load(study / "quotes.npy", mmap_mode="r")
    saved = {s: i for i, s in enumerate(frozen["extra"])}
    missing = []
    for j, s in enumerate(extra):
        if s in saved:
            aux[j] = prev[saved[s], :, 4:7]
        else:
            missing.append(s)
    if not missing:
        return aux
    pos = {s: i for i, s in enumerate(extra)}
    ids = np.array([pos[s] for s in missing], dtype=np.int32)
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "threads": 1,
            "memory_limit": "110MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    ) as con:
        query = """
        with symbols as (
            select security_id, cast(row_number() over (
                order by symbol||'.'||exchange) - 1 as integer) j
            from security_master
            where symbol||'.'||exchange in (select unnest(?))
        ), sessions as (
            select calendar_date as trade_date,
                   cast(row_number() over (order by calendar_date) - 1 as integer) i
            from trade_calendar
            where calendar_date between ?::date and ?::date and is_trading_day=1
        )
        select j,i,case when tradestatus=1 then coalesce(volume,0) else 0 end vol,
               coalesce(preclose,0) pc, coalesce(isST,0) st
        from bars join symbols using(security_id) join sessions using(trade_date)
        where adjustflag='3' and trade_date between ?::date and ?::date
        """
        for year in range(int(days[0][:4]), int(days[-1][:4]) + 1):
            bounds = [f"{year}-01-01", f"{year}-12-31"]
            batch = con.execute(
                query, [missing, days[0], days[-1], *bounds]
            ).fetchnumpy()
            j, i = ids[batch["j"]], batch["i"]
            for col, field in enumerate(("vol", "pc", "st")):
                aux[j, i, col] = batch[field]
    return aux


def verify_prices(aux, extra, days, bars, lookup, events, gaps):
    changes = defaultdict(dict)
    ix = {d: i for i, d in enumerate(days)}
    for r in events + gaps:
        s, i = r["symbol"], ix[r["ex"]]
        assert i not in changes[s], (s, r["ex"])
        changes[s][i] = float(r["multiplier"])
    diff = []
    for j, s in enumerate(extra):
        prices = bars[:, lookup[s]]
        ok = prices["c"] > 0
        assert np.array_equal(aux[j, :, 0] > 0, ok), s
        assert np.array_equal(np.rint(aux[j, ok, 1] * 100), prices["p"][ok]), s
        assert np.array_equal(aux[j, ok, 2], prices["st"][ok]), s
        traded = np.flatnonzero(ok)
        if len(traded) < 2:
            continue
        close = prices["c"][traded] / 100
        pred = close[:-1].copy()
        # A suspended symbol can have multiple actions before the next trade.
        for t, multiplier in sorted(changes[s].items()):
            k = int(np.searchsorted(traded, t))
            if 0 < k < len(traded):
                pred[k - 1] *= multiplier
        observed = aux[j, traded[1:], 1]
        for k in np.flatnonzero(abs(pred - observed) > 0.0001):
            diff.append(
                dict(
                    symbol=s,
                    ex=days[traded[k + 1]],
                    last=days[traded[k]],
                    prior=float(close[k]),
                    pred=float(pred[k]),
                    pc=float(observed[k]),
                )
            )
    return diff


def entitlements(root, ref, data, rights, folder, days, extra, need):
    source = ref / "cn_events_v1"
    stage = root / "reconciliation"
    stage.mkdir()
    events, gaps = build(stage, source, data, rights, days, extra)
    audit = load(stage / "cn_event_audit.json")
    pending = {(r["symbol"], r["ex"]) for r in gaps}
    changes = {
        (r["symbol"], r["ex"]): r
        for r in read(source / "changes.csv")
        if (r["symbol"], r["ex"]) in pending
    }
    hashes, remaining, added = {}, [], []
    for r in gaps:
        s, ex = r["symbol"], r["ex"]
        f = folder / (s[:6] + ".json")
        event = None
        if f.is_file():
            hashes[f.name] = digest(f)
            event = supplement(changes[s, ex], load(f))
        if event is None:
            remaining.append(r)
        else:
            added.append(event)
    audit.update(supplement=hashes, additional=len(added), remaining=len(remaining))
    dump(root / "cn_event_audit.json", audit)
    dump(root / "gaps.json", remaining)
    if added:
        write(root / "added.csv", added)
    official = [
        r
        for r in read(data / "cn_actions.csv")
        if r["symbol"] in need and days[0] <= r["ex"] <= days[-1]
    ]
    events.extend(added)
    combined = sorted(official + events, key=lambda r: (r["symbol"], r["ex"]))
    assert len({(e["symbol"], e["ex"]) for e in combined}) == len(combined)
    write(root / "cn_actions.csv", combined)
    sessions = days[:120] + [r["day"] for r in read(data / "CN_sessions.csv")]
    assert sessions[: len(days)] == days
    ix = {d: i for i, d in enumerate(sessions)}
    delayed = []
    for e in combined:
        row = e.copy()
        for field in ("payment", "listing"):
            if field + "_proxy" in e["source"]:
                row[field] = sessions[ix[e[field]] + 5]
        delayed.append(row)
    write(root / "delay.csv", delayed)
    print(
        "official, additional, supplemented, unresolved",
        len(official),
        len(events),
        len(added),
        len(remaining),
    )
    return events, remaining


def run(root, src, ref, data, db, rights, folder, rawroot, study):
    guard(root)
    schedule_pin = seal(src)
    assert (
        schedule_pin in (PICK_PIN, LIST050, LIST045, LIST040, LIST034, SIZE_PIN)
        and seal(study) == PIN8
    )
    assert ref.resolve() == (ROOT / "reference").resolve()
    assert digest(data / "manifest.json") == PIT_SHA and digest(db) == DB_SHA
    frozen = load(study / "catalog.json")
    locked = load(ref / "cn_ledger_v1/inputs.json")
    meta, bars = raw(rawroot)
    days = meta["days"]
    assert days == frozen["days"] == locked["days"][: len(days)] and days[-1] == LIMIT
    rows = read(src / "choices.csv")
    assert len(rows) == len({(r["universe"], r["week"]) for r in rows})
    assert {r["week"] for r in rows} <= set(days[120:])
    need = {s for r in rows for s in r["selected"].split(",") if s}
    extra = sorted(need - set(locked["symbols"]))
    lookup = {s: i for i, s in enumerate(meta["names"])}
    assert need and set(extra) <= lookup.keys()
    ends = {s: meta["ended"][lookup[s]] for s in extra if meta["ended"][lookup[s]]}
    print("needed, additional, terminal", len(need), len(extra), len(ends))
    aux = auxiliary(db, study, frozen, extra, days)
    events, gaps = entitlements(root, ref, data, rights, folder, days, extra, need)
    diff = verify_prices(aux, extra, days, bars, lookup, events, gaps)
    dump(root / "diff.json", diff)
    with (root / "aux.npz").open("xb") as stream:
        np.savez_compressed(stream, aux=aux)
    dump(
        root / "catalog.json",
        dict(
            pack=frozen["pack"],
            study=PIN8,
            panels=schedule_pin,
            raw=SOURCE,
            aux_sha=digest(root / "aux.npz"),
            fields=["volume", "preclose", "isST"],
            days=days,
            extra=extra,
            ends=ends,
            need=sorted(need),
        ),
    )
    print("aux", aux.shape, "preclose discrepancies", len(diff), diff[:5])


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
