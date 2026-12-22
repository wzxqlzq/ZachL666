"""NDX label sensitivity to dated cash consideration, without changing any picks."""

from collections import defaultdict
from math import fsum, isclose, isfinite
from pathlib import Path

import numpy as np

from studies.manage import digest, verify
from .common import ID, LIMIT, PIT_SHA, ROOT, load, read, seal, write
from .compare import PIN, analysis, calc
from .panel import official, presence


def consideration(event, end, payments):
    """Use the release's conversion/cash proxy once settled, not on the last trade."""
    assert event["end_exclusive"] <= end
    settlement = event["settlement"]
    assert settlement >= event["end_exclusive"]
    if end < settlement:
        return None
    value = float(event["recovery"])
    if event["ratio"]:
        assert isclose(
            value,
            float(event["fixed_cash"] or 0)
            + float(event["ratio"]) * float(event["successor_open"]),
            abs_tol=1e-8,
        )
    if event["terminal_type"] == "liquidation_paid_only":
        assert value == 0
        value = fsum(cash for date, cash in payments if settlement <= date <= end)
    else:
        assert not payments
    assert isfinite(value) and value >= 0
    return value


def revalue(p, events, marks, payments):
    """Keep the original price units and the entry-specific observation horizon."""
    labels = p["returns"].copy()
    settled = np.zeros_like(p["stopped"])
    for kind, i, k in np.argwhere(p["stopped"]):
        assert p["flags"][kind, i, k] == 1 and p["stale"][kind, i, k]
        s = p["names"][k]
        event = events[s]
        start = p["breakout"][i, k] if kind == 2 else p["starts"][i]
        assert p["starts"][i] <= start < p["nxt"][i]
        end = p["days"][start + (59 if kind == 1 else 19)]
        assert p["days"][start] <= event["last_trade"] < event["end_exclusive"]
        assert end <= LIMIT
        value = consideration(event, end, payments.get(s, ()))
        if value is None:
            continue
        # The frozen labels include ex-date scale factors through the final bar.
        # Replace only that bar's closing mark, never adjust dividends twice.
        gross = 1 + labels[kind, i, k]
        assert gross > 0 and marks[s] > 0
        labels[kind, i, k] = gross * value / marks[s] - 1
        settled[kind, i, k] = True
    return labels, settled


def review(root: Path, src: Path, data: Path):
    """Call after common.guard(root) in the enclosing study run. Return six rows."""
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert not root.is_symlink() and verify(ID) == load(root / "run.json")["references"]
    assert seal(src) == PIN and digest(data / "manifest.json") == PIT_SHA
    hashes = load(data / "manifest.json")["files"]
    for f in (
        "US.parquet",
        "US_membership.csv",
        "US_sessions.csv",
        "us_actions.csv",
        "US_securities.csv",
        "US_liquidations.csv",
    ):
        assert digest(data / f) == hashes[f]

    with np.load(src / "NDX.npz") as z:
        p = dict(z)
    meta = read(src / "NDX_choices.csv")
    assert all(x["universe"] == "NDX" for x in meta)
    days, names, raw, _, _ = official(data, "US")
    assert np.array_equal(days, p["days"]) and np.array_equal(names, p["names"])
    events = {
        x["symbol"]: x for x in read(data / "US_securities.csv") if x["end_exclusive"]
    }
    marks = {}
    for s, event in events.items():
        closes = raw[:, names.index(s), 3]
        last = np.flatnonzero(closes > 0)[-1]
        assert days[last] == event["last_trade"]
        marks[s] = closes[last]
    payments = defaultdict(list)
    for x in read(data / "US_liquidations.csv"):
        assert events[x["symbol"]]["terminal_type"] == "liquidation_paid_only"
        payments[x["symbol"]].append((x["paid"], float(x["per_share"])))

    calendar = presence(data, "US", days)
    labels, settled = revalue(p, events, marks, payments)
    old = analysis(p, "NDX", "NDX", 1, calendar, meta)
    actual = analysis(dict(p, returns=labels), "NDX", "NDX", 1, calendar, meta)
    # Count settled observations after the exact same eligibility screens.
    paid = analysis(dict(p, stopped=settled), "NDX", "NDX", 1, calendar, meta)
    assert len(old) == len(actual) == len(paid)
    result = []
    for measure in ("open20", "open60", "break20"):
        for period, first in (("full", "2017"), ("late", "2022")):
            ix = [
                i
                for i, r in enumerate(old)
                if r["measure"] == measure and r["week"] >= first
            ]
            base = calc([old[i] for i in ix], period, False)
            row = calc([actual[i] for i in ix], period, True)
            assert isclose(row["stress"], base["stress"], abs_tol=1e-12)
            assert row["observations"] == base["observations"]
            row.update(
                marked_picked=base["picked"],
                marked_base=base["base"],
                marked_adv=base["adv"],
                delta_adv=row["adv"] - base["adv"],
                settled_picked=sum(paid[i]["terminated"] for i in ix),
                settled_pool=sum(paid[i]["pool_stopped"] for i in ix),
            )
            result.append(row)
    write(root / "us_review.csv", result)
    print(
        "NDX settlement sensitivity: adv uses dated consideration, marked_adv uses last closes"
    )
    return result
