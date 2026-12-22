"""Post-replay attribution of actual entry opportunities on a fixed weekly list.

A campaign is identified by symbol and day of its first fill. Its net result
includes all later fills, dividends, fees and final marks. Currency changes
include path-dependent compounding, so they do not isolate stock-picking alpha.
"""

from dataclasses import dataclass
from math import fsum


@dataclass(frozen=True)
class Snapshot:
    weight: dict
    net: dict
    hhi: float
    initial: float
    terminal: float
    period: tuple


def compact(b):
    """Check entry timing and reduce a completed book without retaining daily lots."""
    initial = prev = b.p["initial"]
    previous, squared = {}, []
    for row, marked in zip(b.daily, b.marked, strict=True):
        day = row["day"]
        assert day not in previous and prev > 0
        previous[day] = prev
        prev = row["nav"]
        total = fsum(marked.values())
        if total:
            squared.append(fsum((v / total) ** 2 for v in marked.values()))

    weight = {}
    for x in b.fills:
        if x["side"] != "BUY":
            continue
        day, symbol = x["day"], x["symbol"]
        signal, fill = b.v.ix[x["signal"]], b.v.ix[day]
        assert signal < fill and x["qty"] > 0
        assert symbol in b.pool[signal] and symbol in b.pool[fill]
        key = symbol, x["entry"]
        if x["layer"] == 1:
            assert x["entry"] == day and key not in weight
            # Use preceding close NAV to remove changes in account scale.
            weight[key] = x["qty"] * x["price"] / previous[day]
        else:
            assert key in weight and x["entry"] < day
    net = {(x["symbol"], x["entry"]): x["net"] for x in b.done}
    assert len(net) == len(b.done) and weight.keys() == net.keys()
    assert abs(fsum(net.values()) - (prev - initial)) < 1e-5
    hhi = fsum(squared) / len(squared) if squared else 0.0
    period = b.daily[0]["day"], b.daily[-1]["day"]
    return Snapshot(weight, net, hhi, initial, prev, period)


def compare(base, trial):
    """Return signed P&L effects in yuan and opportunity coverage fractions.

    Size coverage is sum(min(original weight, new weight)) / sum(original weight).
    Each missed opportunity contributes zero. The largest ten winning campaigns
    and the largest ten initial weights are identified using the base alone.
    Empty reference subsets get zero coverage and a zero denominator count.
    Larger/smaller require at least one basis point of prior NAV to avoid
    counting tiny lot rounding differences. HHI averages invested days only.
    """
    assert base.period == trial.period and base.initial == trial.initial
    a, b = base.weight, trial.weight
    common, new, lost = a.keys() & b.keys(), b.keys() - a.keys(), a.keys() - b.keys()
    winners = sorted(
        (k for k in a if base.net[k] > 0), key=lambda k: (-base.net[k], k)
    )[:10]
    largest = sorted(a, key=lambda k: (-a[k], k))[:10]

    def coverage(keys):
        denom = fsum(a[k] for k in keys)
        return fsum(min(a[k], b.get(k, 0.0)) for k in keys) / denom if denom else 0.0

    both = fsum(trial.net[k] - base.net[k] for k in common)
    gain = fsum(trial.net[k] for k in new)
    dropped = -fsum(base.net[k] for k in lost)
    change = trial.terminal - base.terminal
    assert abs(fsum((both, gain, dropped)) - change) < 2e-5
    return dict(
        common=len(common),
        new=len(new),
        lost=len(lost),
        coverage=len(common) / len(a) if a else 0.0,
        size_coverage=coverage(a),
        larger=sum(b[k] - a[k] >= 0.0001 for k in common),
        smaller=sum(a[k] - b[k] >= 0.0001 for k in common),
        large_n=len(largest),
        large_hit=sum(k in b for k in largest),
        large_size=coverage(largest),
        large_up=sum(k in b and b[k] - a[k] >= 0.0001 for k in largest),
        large_down=sum(k in b and a[k] - b[k] >= 0.0001 for k in largest),
        top_hit=int(bool(winners) and winners[0] in b),
        top10_n=len(winners),
        top10_hit=sum(k in b for k in winners),
        top10_size=coverage(winners),
        top10_base=fsum(base.net[k] for k in winners),
        top10_trial=fsum(trial.net.get(k, 0.0) for k in winners),
        common_pnl=both,
        new_pnl=gain,
        lost_pnl=dropped,
        delta_pnl=change,
        hhi=trial.hhi,
        hhi_delta=trial.hhi - base.hhi,
    )
