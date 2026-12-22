"""Independent per-ticker chronological reconstruction from PIT OHLC, no strategy or broker imports."""

from collections import defaultdict, Counter
from decimal import Decimal, ROUND_HALF_UP
from math import floor, isclose
import json
import duckdb
from settings import SRC, OUT, DATA, read, write

days = [q["day"] for q in read(DATA / "CN_sessions.csv")]
weekly = defaultdict(set)
asof = {}
for q in read(SRC / "base_candidates.csv"):
    weekly[q["week"]].add(q["symbol"])
    asof[q["week"]] = q["asof"]
    assert q["asof"] < q["week"]
names = sorted(set().union(*weekly.values()))
assert len(weekly) == 510 and all(len(a) == 30 for a in weekly.values())
actions = {(r["symbol"], r["ex"]): r for r in read(DATA / "cn_actions.csv")}
lot = {r["symbol"]: int(r["lot_size"]) for r in read(DATA / "CN_membership.csv")}
terminal = {
    r["symbol"]: r for r in read(DATA / "CN_securities.csv") if r["end_exclusive"]
}
ref = OUT / "pool" / "W4"
raw = read(ref / "trades.csv")
broker = {(q["symbol"], q["entry_time"][:10]): q for q in raw}
assert len(broker) == len(raw)
counts = Counter()
events = {}


def amount(n, price):
    return float(
        (Decimal(n) * Decimal(price)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    )


def finish(pos, exitday, price, reason):
    base = pos["n"] * pos["entry_px"]
    fees = 0.0005 * (base + (pos["shares"] * price if exitday else 0))
    net = price * pos["shares"] + pos["income"] - base - pos["rights"] - fees
    pct = 100 * net / (base * 1.0005 + pos["rights"])
    pos.update(exit=exitday, reason=reason, net_pct=pct, net_pnl=net)
    k = pos["symbol"], pos["entry"]
    assert k not in events
    events[k] = pos


def replay(s, bar):
    lot_size = lot[s]
    pending = pos = None
    sell = ""
    past = []
    last = None
    until = ""
    term = terminal.get(s, {})
    for d in sorted(set(days) | {t for t in bar if t < days[0]}):
        if d in weekly:
            week = d
            if s not in weekly[week] and pending:
                pending = None
                counts["cancel"] += 1
        act = actions.get((s, d))
        if act:
            m = float(act["multiplier"])
            past = [tuple(round(x * m, 10) for x in row) for row in past]
            if pending:
                pending["distance"] *= m
            if pos:
                qty = pos["shares"]
                pos["unit"] *= m
                pos["income"] += amount(qty, act["cash"])
                rights = int(qty * Decimal(act["rights"]))
                pos["rights"] += amount(rights, act["price"])
                extra = rights + int(
                    qty * (Decimal(act["bonus"]) + Decimal(act["transfer"]))
                )
                pos["shares"] += extra
                pos["stop"] = round(pos["stop"] * m, 10)
                last = round(last * m, 10)
                if extra:
                    until = max(until, act["listing"])
        if d == term.get("end_exclusive"):
            pending = None
        if d == term.get("settlement") and pos:
            finish(pos, d, float(term.get("recovery") or 0), term["terminal_type"])
            pos = None
            sell = ""
        if d not in bar:
            continue
        op, hi, lo, c = bar[d]
        if d >= days[0]:
            allowed = s in weekly[week] and d < (term.get("end_exclusive") or "9999")
            if sell and d >= until:
                finish(pos, d, op * 0.9995, sell)
                pos = None
                sell = ""
            if pending:
                assert allowed and pos is None
                price = op * 1.0005
                n = floor(100000.0 / pending["distance"] / lot_size) * lot_size
                if n:
                    pos = dict(
                        **pending,
                        entry=d,
                        n=n,
                        shares=n,
                        entry_px=price,
                        unit=price,
                        income=0.0,
                        rights=0.0,
                        stop=max(0.0, price - pending["distance"]),
                        peak_pct=-1e9,
                        day50="",
                        repeat=0,
                    )
                    until = ""
                else:
                    counts["lot"] += 1
                pending = None
            if pos:
                peak = 100 * (c / pos["unit"] - 1)
                if peak > pos["peak_pct"]:
                    pos["peak_pct"] = peak
                if not pos["day50"] and peak >= 50 - 1e-9:
                    pos["day50"] = d
                if not sell:
                    if c <= pos["stop"]:
                        sell = "fixed_stop"
                    elif c < min(low for h, low, x in past[-20:]):
                        sell = "breakdown"
            if allowed and len(past) >= 55 and c > max(r[0] for r in past[-55:]):
                counts["breaks"] += 1
                if pos:
                    pos["repeat"] += 1
                    counts["held_repeat"] += 1
                else:
                    atr = (
                        sum(
                            max(b[0] - b[1], abs(b[0] - a[2]), abs(b[1] - a[2]))
                            for a, b in zip(past[-21:-1], past[-20:], strict=True)
                        )
                        / 20
                    )
                    if atr > 0:
                        pending = dict(symbol=s, signal=d, week=week, distance=2 * atr)
                    else:
                        counts["flat_atr"] += 1
        past.append((hi, lo, c))
        past = past[-55:]
        last = c
    if pending:
        counts["expired"] += 1
    if pos:
        finish(pos, "", last, "")


def run():
    with duckdb.connect(config={"threads": 1, "memory_limit": "96MB"}) as db:
        for start in range(0, len(names), 32):
            chunk = names[start : start + 32]
            store = defaultdict(dict)
            cur = db.execute(
                """select symbol,d,o,h,l,c from read_parquet(?) where v>0
             and quality not in ('suspended','quarantine','no_volume') and symbol in (select unnest(?))""",
                [str(DATA / "CN.parquet"), chunk],
            )
            while batch := cur.fetchmany(8000):
                for s, d, o, h, low, c in batch:
                    store[s][str(d)] = (
                        round(o, 2),
                        round(h, 2),
                        round(low, 2),
                        round(c, 2),
                    )
            for s in chunk:
                bars = store[s]
                replay(s, bars)
                dates = sorted(bars)
                from bisect import bisect_right

                for (symbol, _), q in events.items():
                    if symbol != s:
                        continue
                    a = asof[q["week"]]
                    end = bisect_right(dates, a)
                    assert (
                        end >= 20
                        and dates[end - 1] == a
                        and a < q["week"] <= q["signal"] < q["entry"]
                    )
                    closes = [bars[d] for d in dates[end - 20 : end]]
                    q.update(
                        asof=a,
                        location=sum(
                            (c - low) / (h - low) if h > low else 0.5
                            for o, h, low, c in closes
                        )
                        / 20,
                    )
    print("Raw independent reconstruction", len(events), len(broker), counts)
    assert events.keys() == broker.keys(), (
        list(events.keys() - broker.keys())[:5],
        list(broker.keys() - events.keys())[:5],
    )
    orders = read(ref / "orders.csv")
    signals = {
        (q["symbol"], q["time"][:10]): q["signal_time"][:10]
        for q in orders
        if q["status"] == "FILLED" and q["side"] == "BUY"
    }
    assert set(signals) == events.keys()
    for k, q in events.items():
        r = broker[k]
        assert (
            signals[k] == q["signal"]
            and r["exit_time"][:10] == q["exit"]
            and r["exit_reason"] == q["reason"]
        ), (k, q["exit"], r["exit_time"])
        assert int(r["entry_shares"]) == q["n"] and int(r["shares"]) == q["shares"]
        for field, source in [
            ("entry_px", "entry_price"),
            ("net_pct", "return_pct"),
            ("net_pnl", "net_pnl"),
        ]:
            assert isclose(q[field], float(r[source]), rel_tol=1e-10, abs_tol=1e-6), (
                k,
                field,
                q[field],
                r[source],
            )
    assert counts["breaks"] == len(events) + sum(
        counts[k] for k in ("held_repeat", "cancel", "expired", "flat_atr", "lot")
    )
    write(
        "independent.csv",
        sorted(events.values(), key=lambda q: (q["entry"], q["symbol"])),
    )
    (OUT / "signal_counts.json").write_text(json.dumps(counts, indent=2))
    print(
        "Verified independent fills, exits, lot counts and net outcomes for every event"
    )


if __name__ == "__main__":
    run()
