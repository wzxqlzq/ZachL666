"""Reconstruct entry status using only actual order times and held intervals."""

from collections import Counter
import json
from settings import OUT, read, specs


def rows(n):
    return read(OUT / (n + ".csv"))


log = Counter()
for k in specs:
    all_pairs = [q for q in rows("pairs") if q["key"] == k]
    ledger = {}
    for arm in ("C0", "C"):
        ledger[arm] = {
            (r["symbol"], r["time"][:10]): r
            for r in rows(f"{arm}/{k}/orders")
            if r["side"] == "BUY" and r["status"] in ("FILLED", "REJECTED")
        }
    for arm in ("C0", "C"):
        held = {
            (q["symbol"], q["entry_time"][:10]): q for q in rows(f"{arm}/{k}/trades")
        }
        for t in all_pairs:
            s, d = t["symbol"], t["entry"]
            order = ledger[arm].get((s, d))
            if order:
                cause = {
                    "insufficient_cash": "cash",
                    "cash_limited": "partial",
                    "": "full",
                }[order["reason"]]
            else:
                other = ledger["C" if arm == "C0" else "C0"][s, d]
                sig = other["signal_time"][:10]
                assert any(
                    sym == s and a <= sig < (r["exit_time"][:10] or "9999")
                    for (sym, a), r in held.items()
                )
                cause = "held"
            assert t[arm + "_reason"] == cause
            assert ((s, d) in held) == (cause in ("partial", "full"))
            if (s, d) in held:
                assert t[arm + "_exit_reason"] == held[s, d]["exit_reason"]
            log["pair_sides"] += 1
    for r in rows("switches"):
        if r["key"] != k:
            continue
        z = [q for q in all_pairs if r["period"] == "full" or q["entry"] >= "2022"]
        assert (
            int(r["lost"])
            == int(r["cash_lost"]) + int(r["held_lost"])
            == sum(q["C_reason"] in ("cash", "held") for q in z)
        )
        assert int(r["added"]) == sum(q["C0_reason"] in ("cash", "held") for q in z)
        assert len(z) == sum(int(r[c]) for c in ("added", "lost", "same"))
        assert sum(q["C_reason"] == "cash" for q in z) == int(r["cash_lost"])
        log["summary_rows"] += 1
    for r in rows("common"):
        if r["key"] != k:
            continue
        trades = [
            t
            for t in rows(f"{r['arm']}/{k}/trades")
            if r["period"] == "full" or t["entry_time"][:10] >= "2022"
        ]
        wins = {
            (w["symbol"], w["entry"])
            for w in rows("winners")
            if w["arm"] == r["arm"] and w["key"] == k
        }
        tr = [t for t in trades if (t["symbol"], t["entry_time"][:10]) in wins]
        assert len(tr) == int(r["l1"])
        assert (
            abs(
                sum(float(t["entry_price"]) * int(t["entry_shares"]) for t in tr)
                - float(r["amount"])
            )
            < 0.001
        )
        assert abs(sum(float(t["net_pnl"]) for t in tr) - float(r["pnl"])) < 0.001
        log["winner_checks"] += 1
print(dict(log))
(OUT / "pair_check.json").write_text(json.dumps(dict(log), indent=2))
