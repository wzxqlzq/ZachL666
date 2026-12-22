"""Audit the two CN opening mechanisms on the frozen pools. No counterfactual fills."""

import csv
from collections import defaultdict
from math import fsum
from pathlib import Path

POOLS = {"main": "cap_v1", "pool_r4": "r4_v1", "pool_tw8": "tw_v1"}
MECHANISMS = ("auction", "guard02")


def _breakout(v, pool, x):
    """Independently rebuild the prior high, adjusting only for events known at signal."""
    s = x["symbol"]
    i, j = v.ix[x["signal"]], v.ix[x["day"]]
    bars = v.px[s]
    assert i < j and bars[i, 4] > 0
    assert all(s in pool[t] for t in range(i, j + 1))
    history = []
    for t in range(i - 1, -1, -1):
        if bars[t, 4] > 0:
            history.append(t)
            if len(history) == 55:
                break
    assert len(history) == 55
    events = sorted(
        (k, float(r["multiplier"]))
        for k, r in v.events.get(s, {}).items()
        if history[-1] < k <= i
    )
    high = 0.0
    for t in history:
        price = float(bars[t, 1])
        for k, factor in events:
            if t < k:
                price = round(price * factor, 10)
        high = max(high, price)
    close = float(bars[i, 3])
    assert close > high > 0, (s, x["signal"], close, high)
    return high, close


def _account(b, tag, rows):
    assert b.pool == b.v.pools[POOLS[tag["variant"]]]
    attempts = [x for x in b.orders if x["side"] == "BUY"]
    orders = {(x["day"], x["symbol"]): x for x in attempts}
    trades = {(x["entry"], x["symbol"]): x for x in b.done}
    assert len(attempts) == len(orders) and len(trades) == len(b.done)
    assert trades.keys() == {k for k, x in orders.items() if x["qty"]}
    by_name = defaultdict(list)
    for k, x in orders.items():
        high, close = _breakout(b.v, b.pool, x)
        if k not in trades:
            continue
        t = trades[k]
        assert t["layers"] == 1 and x["open"] == x["price"] <= x["limit"]
        assert x["open"] < x["upper"]
        by_name[x["symbol"]].append(k)
        rows["entries"].append(
            dict(
                **tag,
                symbol=x["symbol"],
                signal=x["signal"],
                high55=high,
                close=close,
                entry=x["day"],
                price=x["price"],
                qty=x["qty"],
                amount=x["amount"],
                exit=t["exit"],
                net=t["net"],
            )
        )
    amounts = {
        s: fsum(orders[k]["amount"] for k in keys) for s, keys in by_name.items()
    }
    net = {s: fsum(trades[k]["net"] for k in keys) for s, keys in by_name.items()}
    gross = fsum(amounts.values())
    positive = fsum(max(p, 0) for p in net.values())
    total = fsum(net.values())
    assert abs(total - (b.daily[-1]["nav"] - b.p["initial"])) < 1e-5
    ranked = sorted(net, key=lambda s: (-net[s], s))
    for s in ranked:
        rows["names"].append(
            dict(
                **tag,
                symbol=s,
                entries=len(by_name[s]),
                amount_share=amounts[s] / gross,
                net=net[s],
                positive_share=max(net[s], 0) / positive if positive else None,
            )
        )
    # A ledger subtraction only, with terminal marks. No reallocation or simulated Sharpe.
    best = ranked[0] if positive else None
    rows["accounts"].append(
        dict(
            **tag,
            attempts=len(orders),
            entries=len(trades),
            names=len(net),
            net=total,
            top_name=best,
            top_net=net.get(best, 0),
            net_ex_top=total - net.get(best, 0),
            top_positive_share=net[best] / positive if best else None,
            top3_positive_share=fsum(max(net[s], 0) for s in ranked[:3]) / positive
            if best
            else None,
            max_amount_share=max(amounts.values()) / gross if gross else None,
        )
    )
    return orders, trades


def _misses(tag, v, orders, other):
    """Each miss is a separate observation. A subsequent fill can follow several misses."""
    for (day, s), x in orders.items():
        if x["status"] not in ("up_limit", "above_bid"):
            continue
        assert not x["qty"] and x["submitted"] > 0
        if x["status"] == "up_limit":
            assert x["open"] == x["upper"]
        else:
            assert tag["mechanism"] == "guard02" and x["limit"] < x["open"] < x["upper"]
        i = v.ix[day]
        window = v.days[i + 1 : i + 21]
        later = [orders[d, s] for d in window if (d, s) in orders]
        assert all(y["signal"] >= day for y in later)
        fill = next((y for y in later if y["qty"]), None)
        peer = other.get((day, s))
        yield dict(
            **tag,
            symbol=s,
            signal=x["signal"],
            day=day,
            status=x["status"],
            ref=x["ref"],
            limit=x["limit"],
            upper=x["upper"],
            open=x["open"],
            peer_filled=int(peer is not None),
            peer_net=peer["net"] if peer else None,
            observed_days=len(window),
            next_signal=later[0]["signal"] if later else "",
            fill_signal=fill["signal"] if fill else "",
            fill_day=fill["day"] if fill else "",
            fill_lag=v.ix[fill["day"]] - i if fill else None,
        )


def report(root, records):
    """Write exclusive CSVs for the three predeclared pool comparisons only."""
    rows = {k: [] for k in ("accounts", "entries", "names", "pairs", "misses")}
    for key in sorted({k for k, _, _ in records}):
        for variant in POOLS:
            pair = dict(key=key, variant=variant)
            books = [records[key, m, variant] for m in MECHANISMS]
            tags = [dict(**pair, mechanism=m) for m in MECHANISMS]
            (oa, a), (og, g) = [
                _account(b, t, rows) for b, t in zip(books, tags, strict=True)
            ]
            common = a.keys() & g.keys()
            assert all(oa[k]["price"] == og[k]["price"] for k in common)
            rows["pairs"].append(
                dict(
                    **pair,
                    common_attempts=len(oa.keys() & og.keys()),
                    common=len(common),
                    auction_only=len(a) - len(common),
                    guard_only=len(g) - len(common),
                    jaccard=len(common) / len(a.keys() | g.keys()) if a or g else None,
                    same_qty=sum(oa[k]["qty"] == og[k]["qty"] for k in common),
                    auction_common_net=fsum(a[k]["net"] for k in common),
                    guard_common_net=fsum(g[k]["net"] for k in common),
                    auction_only_net=fsum(a[k]["net"] for k in a.keys() - common),
                    guard_only_net=fsum(g[k]["net"] for k in g.keys() - common),
                )
            )
            for b, t, o, other in zip(books, tags, (oa, og), (g, a), strict=True):
                rows["misses"].extend(_misses(t, b.v, o, other))
    for label, data in rows.items():
        with (Path(root) / f"selection_{label}.csv").open(
            "x", encoding="utf-8", newline=""
        ) as f:
            out = csv.DictWriter(
                f, fieldnames=list(data[0]) if data else ["key", "variant", "mechanism"]
            )
            out.writeheader()
            out.writerows(data)
