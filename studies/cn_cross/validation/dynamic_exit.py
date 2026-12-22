"""Measure the price path after trimming, only after a simulation has finished."""

from collections import defaultdict
from math import fsum, isclose


def analyze(b, v):
    """Aggregate fills by sale day and stock, independently of the number of legs.

    The endpoint is the close exactly 20 market sessions after the sale. Rebase
    its opening quote for subsequent corporate actions only. Positive avoid20
    is a decline avoided on the sold notional, ignoring any natural exit,
    reinvestment, fees and overlapping horizons. A zero count means the
    corresponding fractions have no observations.
    """
    events = defaultdict(list)
    blocked = set()
    for x in b.fills:
        if x["side"] == "BUY":
            if x["layer"] > 1:
                assert (x["symbol"], x["entry"]) not in blocked
            continue
        if x["reason"] not in ("cap", "budget"):
            continue
        s, day = x["symbol"], x["day"]
        i = v.ix[day]
        assert x["side"] == "SELL" and x["qty"] > 0
        assert v.ix[x["entry"]] <= v.ix[x["signal"]] < i
        assert v.px[s][i, 4] and v.px[s][i, 0] > 0
        assert isclose(x["price"], float(v.px[s][i, 0]) * (1 - b.p["slip"]))
        blocked.add((s, x["entry"]))
        events[i, s].append((x["reason"], float(x["price"] * x["qty"])))

    tail = missing = up = down = 0
    cap, budget, covered, avoided = [], [], [], []
    for (i, s), legs in events.items():
        amount = fsum(x for _, x in legs)
        cap.append(fsum(x for reason, x in legs if reason == "cap"))
        budget.append(fsum(x for reason, x in legs if reason == "budget"))
        j = i + 20
        if j >= len(v.days):
            tail += 1
            continue
        bars = v.px[s]
        if not bars[j, 4]:
            missing += 1
            continue
        start = float(bars[i, 0])
        for d, action in sorted(v.events.get(s, {}).items()):
            if i < d <= j:
                start = round(start * float(action["multiplier"]), 10)
        end = float(bars[j, 3])
        assert start > 0 and end > 0
        up += end > start
        down += end < start
        covered.append(amount)
        avoided.append(amount * (1 - end / start))

    n = len(covered)
    assert n + tail + missing == len(events)
    return dict(
        trim_events=len(events),
        trim_amount=fsum(cap) + fsum(budget),
        trim_cap_amount=fsum(cap),
        trim_budget_amount=fsum(budget),
        trim_n20=n,
        trim_tail=tail,
        trim_missing=missing,
        trim_amount20=fsum(covered),
        trim_up20=up / n if n else 0.0,
        trim_down20=down / n if n else 0.0,
        trim_wret20=-fsum(avoided) / fsum(covered) if n else 0.0,
        trim_avoid20=fsum(avoided),
    )
