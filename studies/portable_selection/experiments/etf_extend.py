"""Continuous extension of 063 to paper launch. Require exact pre-extension equivalence."""

import sys
import json
from pathlib import Path
from types import SimpleNamespace
from datetime import date, datetime, time
from unittest.mock import patch
from hashlib import sha256
import numpy as np
from vnpy_research.data.actions import load_actions
from .common import guard, load, read, seal, write, dump, LIMIT
from .cn_ledger import inputs as frozen
from .paper_book import setup, book, inputs, TZ
from .etf_match import PINS, KEY, MODES, period, hold, account, BASE
from .paper_feed import ANCHOR, LAUNCH
from .panel import presence

PIN = "49ce12857e94e5732f6d70bf47c651f18cf956cb0273c800256784448bb786dd"


def run(root, storage, data):
    guard(root)
    p = setup(storage, data)
    for k, h in dict(PINS, **{"079": PIN}).items():
        assert seal(storage / k) == h
    info = load(storage / "reference/cn_ledger_v1/inputs.json")
    feed = load(storage / "075/feed.json")
    prior = load(storage / "063/sessions.json")
    old = info["days"]
    cutoff = len(old)
    assert old[-1] == ANCHOR and old[120 : 120 + len(prior)] == prior
    v, cal, _, rates, _, _ = frozen(
        storage / "008",
        storage / "reference",
        data,
        p,
        dict(days=old, need=info["symbols"], extra=[]),
        quote_array=np.empty(0),
        make_pools=lambda d, u: None,
    )
    v.days = old + feed["days"]
    v.ix = {d: i for i, d in enumerate(v.days)}
    days = v.days[120:]
    assert len(days) == 2420 and days[-1] == LAUNCH
    extra = {(x["symbol"], x["day"]): x for x in feed["rows"]}
    terms = {}
    for s in v.px:
        more = np.zeros((len(feed["days"]), 7))
        for i, d in enumerate(feed["days"]):
            if (s, d) in extra:
                more[i] = [
                    extra[s, d][k]
                    for k in (
                        "open",
                        "high",
                        "low",
                        "close",
                        "volume",
                        "preclose",
                        "st",
                    )
                ]
        v.px[s] = np.vstack([v.px[s], more[:, :5]])
        terms[s] = np.vstack([rates.reference[s], more[:, 5:]])
        v.ready[s] = np.cumsum(v.px[s][:, 4] > 0) > 55
    for i, d in enumerate(feed["days"], cutoff):
        dt = date.fromisoformat(d)
        cal.append((i, d, dt, datetime.combine(dt, time(9, 30), TZ), p.Quotes(v.px, i)))
    for x in read(data / "cn_actions.csv") + feed["events"]:
        if x["symbol"] in v.px and x["ex"] in v.ix:
            v.events[x["symbol"]][v.ix[x["ex"]]] = x
    act = load_actions(
        data, set(v.px), date.fromisoformat(old[0]), date.fromisoformat(ANCHOR)
    )
    act.update(
        load_actions(
            storage / "075",
            set(v.px),
            date.fromisoformat(feed["days"][0]),
            date.fromisoformat(LAUNCH),
            "events.csv",
        )
    )
    m = SimpleNamespace(
        p=p,
        v=v,
        cal=cal,
        ind=p.Signals(v),
        terms=p.CalendarTerms(v, terms),
        market=SimpleNamespace(actions=act, terminals={}),
    )
    weeks = {
        x["week"]: x["selected"]
        for x in read(storage / "050/choices.csv")
        if x["universe"] == "CSI_n8"
    }
    for x in read(storage / "075/weeks.csv"):
        d = x["effective"]
        if d <= LIMIT:
            assert weeks[d] == x["chosen"]
        else:
            weeks[d] = x["chosen"]
    assert len(weeks) == 511
    active = frozenset()
    pool = []
    for d, u in zip(v.days, presence(data, "CN", v.days), strict=True):
        if d in weeks:
            active = frozenset(weeks[d].split(","))
        active = active & u
        pool.append(active)
    price = np.load(storage / "079/etf.npy")
    nav = {"510500": hold(days, price), "510500_cost": account(days, price)}
    audit = {}
    with (
        patch.object(p.rules, "_board", p.pool_board),
        inputs(root, m, feed),
        np.load(storage / "063/curves.npz") as saved,
    ):
        for mode in MODES:
            b, check = book(m, pool, mode, days[0], False)
            tag = f"base_0_CSI_{KEY}_{mode}"
            nav[mode] = np.array([BASE] + [q["nav"] for q in b.daily])
            assert np.array_equal(nav[mode][: len(prior) + 1], saved[tag]), mode
            prefix = [q for q in b.orders if q["day"] <= LIMIT]
            sig = sha256(
                json.dumps(prefix, sort_keys=True, default=str).encode()
            ).hexdigest()
            assert sig == next(
                x["order_sha"]
                for x in read(storage / "063/accounts.csv")
                if x["tag"] == tag
            )
            # No missing December bars for overnight holdings or attempted orders.
            for j, row in enumerate(b.daily):
                if row["day"] > ANCHOR:
                    assert all(
                        (s, row["day"]) in extra for s in b.daily[j - 1]["holdings"]
                    ), row["day"]
            assert all(
                (x["symbol"], x["day"]) in extra for x in b.orders if x["day"] > ANCHOR
            )
            audit[mode] = dict(
                **check, matched=len(prefix), prefix=sig, prior_days=len(prior)
            )
            write(
                root / (mode + "_tail.csv"), [x for x in b.orders if x["day"] > LIMIT]
            )
            print(mode, check["days"], len(prefix), nav[mode][-1])
    dump(root / "audit.json", audit)
    rows = period(days, nav, "extended")
    for start in ["2022-01-01", "2025-01-01", "2026-01-01", "2026-09-25"]:
        rows += period(
            days, nav, "from" + start, next(i for i, d in enumerate(days) if d >= start)
        )
    write(root / "metrics.csv", rows)
    write(
        root / "curves.csv",
        [
            dict(day=d, **{k: v[i + 1] for k, v in nav.items()})
            for i, d in enumerate(days)
        ],
    )
    print("continuous", len(rows))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
