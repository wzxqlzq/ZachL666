"""Rank pending first orders using prior information, then diagnose filled entries."""

from collections import Counter
from math import fsum, isfinite


def order(symbols, signals, i, mode):
    """Return a priority list. The execution engine checks quote and pool eligibility."""
    if mode == "code":
        return sorted(symbols)
    if mode == "reverse":
        return sorted(symbols, reverse=True)
    if mode != "trend":
        raise ValueError(f"Unknown first-order priority {mode!r}")
    if i < 1:
        raise ValueError("Trend ranking requires a previous close")

    def ranking(s):
        # The signal provider handles suspended days using the last valid bars.
        efficiency = signals(s, i - 1)[1]
        assert isfinite(efficiency)
        return -efficiency, s

    return sorted(symbols, key=ranking)


def diagnose(b, v, signals):
    """Count same-open competition and reductions exactly one market session later.

    Pre-entry ATR%, signed efficiency and entry-day closing cap are equally
    weighted across first fills. The weighted efficiency uses fill notional as
    a fraction of prior NAV, removing differences in account scale over time.
    Count cap and budget sells once each per symbol/entry. The combined rate
    counts their union over entries with an observable next market session.
    """
    daily = {}
    previous = b.p["initial"]
    for day, caps, marked in zip(b.daily, b.lines, b.marked, strict=True):
        daily[day["day"]] = day, caps, marked, previous
        previous = day["nav"]

    counts = Counter()
    entries, cap, budget = set(), set(), set()
    efficiency, atr, lines, weights = [], [], [], []
    late = over = 0
    for fill in b.fills:
        symbol, entry, day = fill["symbol"], fill["entry"], fill["day"]
        key = symbol, entry
        if fill["side"] == "SELL":
            if fill["reason"] not in ("cap", "budget"):
                continue
            assert key in entries and v.ix[entry] < v.ix[day]
            if v.ix[day] == v.ix[entry] + 1:
                (cap if fill["reason"] == "cap" else budget).add(key)
            continue
        if fill["layer"] != 1:
            continue
        assert fill["side"] == "BUY" and entry == day and key not in entries
        entries.add(key)
        counts[day] += 1
        row, caps, marked, prev = daily[day]
        i = v.ix[day]
        assert 0 <= v.ix[fill["signal"]] < i
        pct, eff = signals(symbol, i - 1)
        assert isfinite(eff) and isfinite(pct) and pct >= 0
        efficiency.append(eff)
        atr.append(pct)
        lines.append(caps[symbol])
        weights.append(fill["price"] * fill["qty"] / prev)
        over += int(marked[symbol] > caps[symbol] * row["nav"])
        late += int(day == b.daily[-1]["day"])

    count = len(entries)
    observable = count - late
    conflicts = len(cap | budget)
    assert conflicts <= observable
    contest = [r for r in b.daily if r["offered"] >= 2]
    ration = [r for r in contest if counts[r["day"]] and r["rejected"]]
    return dict(
        first_count=count,
        multi_days=sum(n >= 2 for n in counts.values()),
        contest_days=len(contest),
        ration_days=len(ration),
        entry_eff=fsum(efficiency) / count if count else 0.0,
        entry_atr_pct=fsum(atr) / count if count else 0.0,
        entry_line=fsum(lines) / count if count else 0.0,
        entry_eff_weighted=(
            fsum(w * e for w, e in zip(weights, efficiency, strict=True))
            / fsum(weights)
            if count
            else 0.0
        ),
        entry_over=over,
        next_n=observable,
        next_cap=len(cap),
        next_budget=len(budget),
        next_both=len(cap & budget),
        next_any=conflicts,
        next_rate=conflicts / observable if observable else 0.0,
    )
