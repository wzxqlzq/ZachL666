"""Confirm archived single-entry policies without using the opening price to size."""

import json
from hashlib import sha256
from multiprocessing import get_context
import gc
import sys
import numpy as np
from studies.cn_cross.experiments import dynamic, dynamic_near
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.pursuit_check import seal
from .paired import (
    ROOT,
    config,
    prepare,
    policy,
    executions,
    KEYS,
    REFS,
    grid,
    compare_old,
    validate_pairs,
    write_json,
)
from .metric_screen import PLANS, PROBE
from .neighbours import PairedBook, terminal_schedule, audit
from .multi import getbench, assess

PIN062 = "c48973bdd7116a0c5b6fbe52d9beeb999f290690c7d271e73e2a7444e8635119"
SINGLE = ("single", "legacy")
ENV = {}


def rules(key):
    if not key[:3].isdigit():
        meta = grid()[key]
        assert meta["entry"] != 18
        p = policy(key)
        p["gap"] = {"R": None, "L": 0.0, "H": 0.02}[meta["align"]]
        return "B", p
    run, book, tag = key.split("_", 2)
    if run in ("030", "031"):
        table = dynamic.grid() if run == "030" else dynamic_near.neighborhood()
        meta = table[key[4:]]
        assert book == meta["base"] and book in ("S22", "S30")
        return "B", dict(
            PROBE[dynamic.BOOKS[book]],
            ceiling=meta["cap"] / 100,
            budget=meta["limit"] / 100,
            active=meta["kind"] == "A",
            mode="F",
            gap=None,
            priority="code",
        )
    assert run in ("027", "029") and book in ("B", "D", "F")
    p = (PLANS if run == "027" else PROBE)[tag]
    assert len(p["caps"]) == 1 and p["trail"] and p["stops"] == [2.0]
    return book, dict(
        p, ceiling=0.0, budget=0.0, active=False, mode="F", gap=None, priority="code"
    )


class ReplayBook(PairedBook):
    def __init__(self, h, v, p, pool, signals, prices, engine, schedule):
        assert p["risks"][0] in (0.006, 0.0075, 0.009, 0.01) and len(p["risks"]) == 1
        super().__init__(
            h,
            v,
            dict(p, risks=[0.01]),
            pool,
            signals,
            prices,
            engine,
            schedule=schedule,
        )
        self.p = p

    def line(self, s, i):
        if self.p["mode"] == "F":
            return self.p["ceiling"]
        return super().line(s, i)

    def buys_before_open(self, day, marks, quotes=None):
        if not self.p["legacy"]:
            return super().buys_before_open(day, marks, quotes)
        # Legacy signal equity is locked at signal, no per-name capital ceiling.
        assert self.p["caps"] == [0] and not self.p["budget"] and self.p["gap"] is None
        assert quotes is None
        return self.legacy_orders(day, marks)

    def legacy_orders(self, day, marks):
        from .book import (
            buy_price,
            base_ticket,
            affordable,
            required,
            buy_lots,
            distance,
        )
        from math import fsum

        cash = self.account.cash
        used = fsum(distance(t, marks[s]) for s, t in self.trades.items())
        result = []
        for s in sorted(list(self.buys)):
            if s not in self.pool[self.i]:
                del self.buys[s]
                continue
            sig, initial, n = self.buys[s]
            info = self.terms.get(s, self.i)
            if not info or info.st:
                result.append(
                    base_ticket(
                        s,
                        day,
                        "BUY",
                        sig,
                        "risk_warning" if info else "no_reference",
                        info,
                        0,
                        0,
                    )
                )
                continue
            bid = buy_price(info, self.exec.guard)
            target = buy_lots(s, initial * self.p["risks"][0] / (2 * n))
            q = affordable(s, day, target, cash, bid, self.exec.slip)
            reserve = required(s, day, q, bid, self.exec.slip)
            x = base_ticket(
                s, day, "BUY", sig, "cash" if q < target else "entry", info, q, bid
            )
            x.update(atr=n, reserved=reserve, risk=2 * n * q, target=target)
            result.append(x)
            cash -= reserve
            assert cash >= -1e-5
        self.cash_claims(day)
        return result, used


def environment(args):
    h, v, cal, signal, prices = prepare(args, multi=True)
    days = list(v.days[120:])
    total, price = getbench(days)
    assert seal(ROOT / "062")[0] == PIN062
    hist = read(ROOT / "061/history.csv")
    schedule = terminal_schedule(args, h)
    plans = {}
    links = {}
    seen = {}
    for row in hist:
        if row["route"] not in SINGLE:
            continue
        k = row["strategy"]
        item = rules(k)
        token = json.dumps(item, sort_keys=True)
        canonical = seen.setdefault(token, k)
        links[k] = canonical
        if k == canonical:
            plans[k] = item
    assert len(links) == 329 and all(links[k] == k for k in KEYS)
    write_json(
        args.root / "mapping.json",
        dict(plans=plans, alias=links, primary=PIN062, argv=sys.argv),
    )
    ENV.update(
        h=h,
        v=v,
        cal=cal,
        signal=signal,
        prices=prices,
        schedule=schedule,
        total=total,
        price=price,
        days=days,
        plans=plans,
        market=args.market,
        root=args.root,
        archive=args.archive,
    )
    return plans, links


def replay(k, engine, start=2017, remove=()):
    e = ENV
    code, p = e["plans"][k]
    v = e["v"]
    pool = v.pools[REFS[code]]
    if start != 2017 or remove:
        pool = [
            x.difference(remove) if d >= str(start) else frozenset()
            for x, d in zip(pool, v.days, strict=True)
        ]
    b = ReplayBook(
        e["h"], v, p, pool, e["signal"], e["prices"], engine, e["schedule"]
    ).run(e["cal"])
    assert not b.frozen
    check = audit(v, b.daily, b.orders, e["schedule"])
    return b, check


def one(k):
    e = ENV
    out = []
    for m, engine in executions(e["market"]).items():
        b, checked = replay(k, engine)
        if k in KEYS:
            compare_old(e["archive"], k, m, b)
        s, nav = assess(k, m, b, e["days"], e["total"], e["price"], exits=False)
        assert checked["days"] == len(nav) - 1
        s.update(
            variant="normal",
            sig=sha256(nav.tobytes()).hexdigest(),
            error=checked["max_error"],
            conversions=len(b.conversions),
        )
        out.append((s, nav[1:]))
    return out


def collect(args):
    plans, links = environment(args)
    out = []
    paths = {}
    print("cohort", len(plans), flush=True)

    def save(pair):
        for row, nav in pair:
            out.append(row)
            key = row["strategy"] + "__" + row["case"]
            paths[key] = nav
        if len(out) % 20 == 0 or len(out) < 12:
            print(len(out), row["strategy"], row["sharpe"], flush=True)

    # Confirm both baseline paths before broadening the comparison.
    for k in KEYS:
        save(one(k))
    gc.collect()
    gc.freeze()
    with get_context("fork").Pool(2) as pool:
        for pair in pool.imap(one, [k for k in plans if k not in KEYS], chunksize=2):
            save(pair)
    assert validate_pairs(out, plans) == {"normal"}
    write(args.root / "retested.csv", out)
    with (args.root / "retested.npz").open("xb") as f:
        np.savez_compressed(f, **paths)
    print(
        "audited", len(out), sum(x["days"] for x in out), max(x["error"] for x in out)
    )


if __name__ == "__main__":
    collect(config())
