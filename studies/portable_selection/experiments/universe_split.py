"""Explain the two A-share accounts by matching an instrument and breakout date.

The effective list for the signal, not the later execution, determines overlap.
Index membership is measured on actual entry, as in the existing trade ledger.
Amounts in the two outputs are additive net P&L in units of CNY 10,000, including
open positions at their terminal marks. These are realized account paths, so
deleting a row would not simulate the freed capital or later replacement orders.
"""

import csv
import gzip
from bisect import bisect_right
from collections import defaultdict
from math import fsum

import numpy as np

from .common import load, read, write
from .panel import presence

MODES = ("auction", "guard02")
BUCKETS = ("both", "shared", "unique")


def _roster(choices, arms):
    roster = {arm: {} for arm in arms}
    for r in read(choices):
        arm, week = r["universe"], r["week"]
        if arm not in roster:
            continue
        names = r["selected"].split(",") if r["selected"] else []
        assert r["asof"] < week and week not in roster[arm]
        assert len(set(names)) == len(names) == int(r["slots"])
        roster[arm][week] = set(names)
    weeks = sorted(roster[arms[0]])
    assert weeks and all(set(weeks) == set(x) for x in roster.values())
    return weeks, roster


def _book(accounts, tag, trades, count, curve, live, weeks, own):
    """Match each single-entry trade to a filled ticket. Keep rejects separately."""
    buys, rejected = {}, {}
    with gzip.open(
        accounts / f"{tag}_orders.csv.gz", "rt", encoding="utf-8-sig", newline=""
    ) as stream:
        for order in csv.DictReader(stream):
            if order["side"] != "BUY":
                continue
            d, s, signal = order["day"], order["symbol"], order["signal"]
            assert signal in live and d in live and signal < d
            if int(order["qty"]) > 0:
                assert (d, s) not in buys
                buys[d, s] = signal
            else:
                rejected[signal, s] = order["status"]
    assert len(buys) == len(trades) == count
    assert len(curve) == len(live) + 1
    assert abs(fsum(float(t["net"]) for t in trades) - (curve[-1] - curve[0])) < 1e-5
    filled = {}
    for trade in trades:
        d, s = trade["entry"], trade["symbol"]
        signal = buys.pop((d, s))
        pos = bisect_right(weeks, signal) - 1
        assert pos >= 0 and (signal, s) not in filled
        week = weeks[pos]
        assert s in own[week] and live[d]
        member = int(s in live[d])
        assert member == int(trade["member"])
        filled[signal, s] = dict(
            week=week,
            symbol=s,
            signal=signal,
            entry=d,
            exit=trade["exit"],
            member=member,
            net=float(trade["net"]) / 1e4,
        )
    assert not buys
    return filled, rejected


def _split(keys, own, peer, peer_roster):
    """A shared nomination can fail to generate a buy order in the other book."""
    other, rejected = peer
    details = []
    for key, trade in sorted(own[0].items()):
        nominated = trade["symbol"] in peer_roster[trade["week"]]
        if key in other:
            assert nominated
            bucket, status = "both", "filled"
        elif nominated:
            bucket, status = "shared", rejected.get(key, "no_ticket")
        else:
            bucket, status = "unique", "not_selected"
        details.append(
            dict(
                **keys,
                bucket=bucket,
                **trade,
                peer_status=status,
                peer_entry=other[key]["entry"] if key in other else "",
            )
        )
    rows = []
    for bucket in (*BUCKETS, "total"):
        group = [t for t in details if bucket == "total" or t["bucket"] == bucket]
        inside = [t["net"] for t in group if t["member"]]
        outside = [t["net"] for t in group if not t["member"]]
        rows.append(
            dict(
                **keys,
                bucket=bucket,
                buys=len(group),
                inside_buys=len(inside),
                outside_buys=len(outside),
                net=fsum(t["net"] for t in group),
                inside_net=fsum(inside),
                outside_net=fsum(outside),
            )
        )
    for field in (
        "buys",
        "inside_buys",
        "outside_buys",
        "net",
        "inside_net",
        "outside_net",
    ):
        assert abs(fsum(r[field] for r in rows[:-1]) - rows[-1][field]) < 1e-9
    return rows, details


def decompose(root, choices, accounts, data, targets, reference="CSI", scenario="base"):
    """Call from a guarded run after checking the inputs' seals.

    choices is a CSV path. accounts contains the matching cn_ledger replay.
    Each target is a separate comparison. The repeated reference rows must
    not be added across targets, or across the two execution mechanisms.
    """
    targets = [targets] if isinstance(targets, str) else list(targets)
    arms = [reference, *targets]
    assert targets and len(set(arms)) == len(arms)
    weeks, roster = _roster(choices, arms)
    days = load(accounts / "meta.json")["days"]
    assert days == sorted(set(days))
    live = dict(zip(days, presence(data, "CN", days), strict=True))
    counts = {}
    for r in read(accounts / "accounts.csv"):
        if r["scenario"] == scenario and r["arm"] in roster:
            key = r["case"], r["arm"]
            assert key not in counts
            counts[key] = int(r["buys"])
    assert set(counts) == {(mode, arm) for mode in MODES for arm in arms}
    tags = {key: f"{scenario}__{key[1]}__{key[0]}" for key in counts}
    wanted = set(tags.values())
    trades = defaultdict(list)
    with (accounts / "trades.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["tag"] in wanted:
                trades[row["tag"]].append(row)

    summary, details = [], []
    with np.load(accounts / "nav.npz") as curves:
        for mode in MODES:
            books = {}
            for arm in arms:
                tag = tags[mode, arm]
                books[arm] = _book(
                    accounts,
                    tag,
                    trades[tag],
                    counts[mode, arm],
                    curves[tag],
                    live,
                    weeks,
                    roster[arm],
                )
            for target in targets:
                for arm, peer in ((reference, target), (target, reference)):
                    keys = dict(target=target, case=mode, scenario=scenario, arm=arm)
                    rows, records = _split(keys, books[arm], books[peer], roster[peer])
                    summary.extend(rows)
                    details.extend(records)
    write(root / "split.csv", summary)
    if details:
        write(root / "split_trades.csv", details)
    return summary
