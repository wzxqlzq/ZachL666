"""Audit frozen CN accounts on the same active dates under both A-share executions."""

import sys
import csv
import gzip
from datetime import date, datetime, time
from zoneinfo import ZoneInfo
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import patch
from functools import partial, lru_cache
from math import fsum
from pathlib import Path
import numpy as np
from studies.manage import digest
from vnpy_research.data.actions import load_actions
from .common import guard, read, write, dump, load, seal, PIT_SHA, ROOT, LIMIT
from .panel import presence
from .cn_inputs import GROUPS
from .cn_actions import PIN8

PIN11 = "4fd22ba04df26b8bdd066128c269d415940b14f743372ec14c28d8cd6503e710"
ARMS = (*GROUPS, "inside10", "outside10")


def form(days, live, rows):
    pools = {g: [] for g in ARMS}
    weeks = {
        (x["universe"], x["week"]): frozenset(x["selected"].split(",")) for x in rows
    }
    active = dict.fromkeys(ARMS, frozenset())
    for d, s in zip(days, live, strict=True):
        if ("CSI", d) in weeks:
            for k in GROUPS:
                active[k] = weeks[k, d]
                assert len(active[k]) == 10
            active["inside10"] = active["all"] & s
            active["outside10"] = active["all"] - s
        active["CSI"] &= s
        for k in ["outside", "exliq"]:
            active[k] -= s
        assert (active["inside10"] | active["outside10"]) == active[
            "all"
        ] and not active["inside10"] & active["outside10"]
        for k in ARMS:
            pools[k].append(active[k])
    return pools


def inputs(src, ref, data, replay, meta, *, quote_array=None, make_pools=None):
    lock = ref / "cn_ledger_v1"
    info = load(lock / "inputs.json")
    days = meta["days"]
    n = len(days)
    assert days == info["days"][:n] and digest(lock / "bars.npy") == info["bar_sha"]
    old = np.load(lock / "bars.npy", mmap_mode="r")
    refbar = np.load(lock / "reference.npy", mmap_mode="r")
    raw = (
        np.load(src / "quotes.npy", mmap_mode="r")
        if quote_array is None
        else quote_array
    )
    keep = set(meta["need"])
    px = {s: np.asarray(old[j, :n]) for j, s in enumerate(info["symbols"]) if s in keep}
    terms = {
        s: np.asarray(refbar[j, :n]) for j, s in enumerate(info["symbols"]) if s in keep
    }
    for i, s in enumerate(meta["extra"]):
        px[s] = np.asarray(raw[i, :, :5])
        terms[s] = np.asarray(raw[i, :, 5:])
    assert set(px) == set(terms) == keep
    v = SimpleNamespace(
        days=days,
        ix={d: i for i, d in enumerate(days)},
        px=px,
        events=defaultdict(dict),
        ready={s: np.cumsum(b[:, 4] > 0) > 55 for s, b in px.items()},
    )
    v.levels = lru_cache(140000)(partial(replay.Inputs.levels, v))
    signal = replay.Signals(v)
    prices = replay.CalendarTerms(v, terms)
    prices.get = lru_cache(30000)(prices._get)
    cal = []
    for i, day in enumerate(days[120:], 120):
        dt = date.fromisoformat(day)
        stamp = datetime.combine(dt, time(9, 30), ZoneInfo("Asia/Shanghai"))
        cal.append((i, day, dt, stamp, replay.Quotes(px, i)))
    live = presence(data, "CN", days)
    pools = (
        form(days, live, read(src / "choices.csv"))
        if make_pools is None
        else make_pools(days, live)
    )
    return v, cal, signal, prices, pools, live


def schedule(v, data, meta, last):
    out = defaultdict(dict)
    for t in read(data / "CN_securities.csv"):
        day, s = t["end_exclusive"], t["symbol"]
        if s in v.px and day and day in v.ix:
            out[day][s] = t
    for s, end in meta["ends"].items():
        traded = np.flatnonzero(v.px[s][:, 4] > 0)
        if not traded.size:
            continue
        i = int(traded[-1])
        day = next((d for d in v.days[i + 1 :] if d >= end), None)
        if day is None:
            continue
        p = float(v.px[s][i, 3])
        out[day][s] = dict(
            symbol=s,
            terminal_type="use_last" if last else "unresolved",
            settlement=day,
            end_exclusive=day,
            recovery=p if last else "",
            ratio=1 if last else "",
            successor_open=p if last else "",
        )
    return out


def assemble(act, v, meta):
    gaps = load(act / "gaps.json")
    for e in load(act / "diff.json"):
        assert e["symbol"] in {"002087.SZSE", "600647.SSE"} and e["ex"] == "2024-06-14"
        gaps.append(
            dict(
                symbol=e["symbol"],
                ex=e["ex"],
                multiplier=e["pc"] / e["pred"],
                reason="preclose",
            )
        )
    gaps_by_day = defaultdict(dict)
    for r in gaps:
        gaps_by_day[r["ex"]][r["symbol"]] = float(r["multiplier"])
    audit = load(act / "cn_event_audit.json")
    watch = {
        (r["symbol"], r["ex"])
        for k in ("basis_watch", "archive_without_change", "raw_without_change")
        for r in audit[k]
    }
    return gaps_by_day, watch


def market(v, act, scenario, terminal, gaps):
    fname = "delay.csv" if scenario == "delay" else "cn_actions.csv"
    actions = load_actions(
        act,
        set(v.px),
        date.fromisoformat(v.days[0]),
        date.fromisoformat(v.days[-1]),
        fname,
    )
    events = defaultdict(dict)
    for x in read(act / fname):
        events[x["symbol"]][v.ix[x["ex"]]] = x
    for d, names in gaps.items():
        for s, m in names.items():
            i = v.ix[d]
            assert i not in events[s]
            events[s][i] = dict(
                symbol=s,
                ex=d,
                multiplier=m,
                cash="0",
                bonus="0",
                transfer="0",
                rights="0",
                listing="",
                payment="",
                source="price_only",
            )
    if v.events:

        def factors(table):
            return {
                (s, i): float(r["multiplier"])
                for s, z in table.items()
                for i, r in z.items()
            }

        assert factors(v.events) == factors(events)
    v.events = events
    return SimpleNamespace(
        actions=actions,
        terminals={date.fromisoformat(day): set(u) for day, u in terminal.items()},
    )


def baseline(src, mode, nav, orders):
    with np.load(src / "nav.npz") as old:
        other = old["original_000__" + mode][: len(nav)]
        assert np.array_equal(nav, other), (
            nav[:5],
            other[:5],
            np.flatnonzero(nav != other)[:10],
        )
    with gzip.open(
        src / f"original_000__{mode}.csv.gz", "rt", encoding="utf-8-sig"
    ) as f:
        old_orders = [x for x in csv.DictReader(f) if x["day"] <= LIMIT]
    assert len(old_orders) == len(orders)
    for x, y in zip(old_orders, orders, strict=True):
        assert x == {k: "" if v is None else str(v) for k, v in y.items()}, (x, y)
    print("matched", mode, len(nav) - 1, len(orders))


def inspect(v, b, gaps, watch):
    hits = []
    for i, row in enumerate(b.daily[:-1], 121):
        day = v.days[i]
        for s, qty in row["holdings"].items():
            r = v.events.get(s, {}).get(i, {})
            if r or (s, day) in watch:
                hits.append(
                    dict(
                        symbol=s,
                        day=day,
                        qty=qty,
                        source=r.get("source", "missing"),
                        gap=s in gaps.get(day, {}),
                        watch=(s, day) in watch,
                        proxy="_proxy" in r.get("source", ""),
                        multiplier=r.get("multiplier", ""),
                    )
                )
    return hits


def run(root, src, ref, data, act):
    guard(root)
    assert (
        seal(src) == PIN8
        and seal(act) == PIN11
        and digest(data / "manifest.json") == PIT_SHA
        and ref.resolve() == (ROOT / "reference").resolve()
    )
    replay_accounts(root, src, ref, data, act, load(src / "catalog.json"))


def replay_accounts(
    root, src, ref, data, act, meta, *, check_original=True, delay=True, **kwargs
):
    """Call only after the caller verifies the sealed schedule, data and replay inputs."""
    sys.path.insert(0, str(src))
    from cnfreeze.ashare import pool_replay as p
    from cnfreeze.ashare.paired import validate_pairs

    frozen = load(src / "experiment.json")
    assert frozen["primary"] == p.KEY and p.policy(p.KEY) == frozen["policy"]
    v, cal, signal, prices, pools, live = inputs(src, ref, data, p, meta, **kwargs)
    gaps, watch = assemble(act, v, meta)

    class Book(p.PoolBook):
        def settle(self, d, day):
            super().settle(d, day)
            for s, m in gaps.get(day, {}).items():
                if s in self.buys:
                    sig, capital, n = self.buys[s]
                    self.buys[s] = sig, capital, n * m
                if s in self.trades:
                    self.trades[s].update(m, 0, 0)
                    self.account.marks[s] = round(self.account.marks[s] * m, 10)
                    self.account.positions[s].stop *= m

    rows, curves, trades, entitlements, claims = [], {}, {}, [], []
    todo = ["base", "delay"] if delay else ["base"]
    with patch.object(p.rules, "_board", p.pool_board):
        for scenario in todo:
            terminal = schedule(v, data, meta, scenario == "last")
            h = market(v, act, scenario, terminal, gaps)
            for arm in pools:
                pool = pools[arm]
                for m, engine in p.executions("CN").items():
                    tag = scenario + "__" + arm + "__" + m
                    print("begin", tag)
                    b = Book(
                        h,
                        v,
                        p.policy(p.KEY),
                        pool,
                        signal,
                        prices,
                        engine,
                        schedule=terminal,
                    ).run(cal)
                    assert not b.frozen
                    nav = np.array([p.INITIAL] + [r["nav"] for r in b.daily])
                    if check_original and arm == "CSI" and scenario == "base":
                        baseline(src, m, nav, b.orders)
                    check = p.audit(v, b.daily, b.orders, terminal)
                    assert (
                        check["days"] == len(cal)
                        and abs(fsum(t["net"] for t in b.done) - (nav[-1] - p.INITIAL))
                        < 1e-5
                    )
                    for x in b.orders:
                        if x["side"] == "BUY":
                            p._breakout(v, pool, x)
                    for s, sig, d in b.cancelled:
                        assert s in pool[v.ix[sig]] and s not in pool[v.ix[d]]
                    hits = inspect(v, b, gaps, watch)
                    entitlements.extend(dict(tag=tag, **x) for x in hits)
                    for x in b.conversions:
                        claims.append(dict(tag=tag, **x))
                        if x["symbol"] in meta["ends"] and "last" not in todo:
                            todo.append("last")
                    row = p.stats(p.KEY, m, b)
                    assert row["buys"] == len(b.done) and row["fills"] == check["fills"]
                    row.update(
                        variant=scenario + "__" + arm,
                        scenario=scenario,
                        arm=arm,
                        cancelled=len(b.cancelled),
                        names=len({t["symbol"] for t in b.done}),
                        avg_hold=np.mean([len(r["holdings"]) for r in b.daily]),
                        seats=np.mean([len(o) for o in pool[120:]]),
                        proxy=sum(x["proxy"] for x in hits),
                        gaps=sum(x["gap"] for x in hits),
                        watch=sum(x["watch"] for x in hits),
                        conversions=len(b.conversions),
                        **check,
                    )
                    rows.append(row)
                    print(
                        "done",
                        tag,
                        round(nav[-1]),
                        row["buys"],
                        row["proxy"],
                        row["gaps"],
                        row["watch"],
                        len(b.conversions),
                    )
                    curves[tag] = nav
                    trades[tag] = [
                        dict(
                            tag=tag,
                            **t,
                            member=int(t["symbol"] in live[v.ix[t["entry"]]]),
                        )
                        for t in b.done
                    ]
                    p.tape(root / f"{tag}_orders.csv.gz", b.orders)
                    p.tape(root / f"{tag}_daily.csv.gz", b.daily)
    assert len(validate_pairs(rows, keys=(p.KEY,))) == len(pools) * len(todo)
    write(root / "accounts.csv", rows)
    write(root / "trades.csv", [x for group in trades.values() for x in group])
    write(root / "entitlements.csv", entitlements)
    dump(root / "claims.json", claims)
    dump(
        root / "meta.json",
        dict(days=v.days[120:], policy=frozen["policy"], scenarios=todo),
    )
    np.savez_compressed(root / "nav.npz", **curves)
    print(
        "validated",
        len(curves),
        sum(r["attempts"] for r in rows),
        max(r["max_error"] for r in rows),
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
