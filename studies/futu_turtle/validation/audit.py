"""Independently reconcile shares, cash and the recorded fills. No broker calls."""

import csv, json, sys, math
from datetime import datetime
from pathlib import Path
from collections import Counter, defaultdict
from ..experiments.market import SYMS, save, rows


def read(p):
    with p.open() as f:
        return list(csv.DictReader(f))


def audit(run):
    info = json.loads((run / "summary.json").read_text())
    verifies = {}
    for scen in info["scenarios"]:
        folder = run / scen["name"]
        x = read(folder / "orders.csv")
        cash = scen["capital"]
        held = Counter()
        inc = defaultdict(float)
        if (folder / "income.csv").exists():
            for r in read(folder / "income.csv"):
                inc[r["date"]] += float(r["amount"])
        bytime = defaultdict(list)
        for r in x:
            assert r["symbol"] in SYMS
            when = datetime.fromisoformat(r["time"])
            if scen["name"] != "equal":
                assert (
                    datetime.fromisoformat(r["source_end"]) <= when and when.hour >= 10
                )
            q = int(r["qty"])
            assert q == math.floor(float(r["requested"])) > 0
            buy = r["side"] == "BUY"
            fill = float(r["raw"]) * (1 + (1 if buy else -1) * scen["slip"] / 10000)
            assert abs(float(r["fill"]) - fill) < 1e-7
            fees = sum(
                float(r[k])
                for k in ["commission", "platform", "settlement", "cat", "sec", "taf"]
            )
            assert abs(fees - float(r["fees"])) < 1e-7
            delta = q * fill * (-1 if buy else 1) - fees
            assert abs(delta - float(r["cash_change"])) < 1e-6
            bytime[r["time"][:10]].append(
                (r["symbol"], q if buy else -q, delta, float(r["cash"]))
            )
        daily = read(folder / "daily.csv")
        assert len(daily) == info["days"]
        for r in daily:
            cash += inc[r["date"]]
            for s, q, delta, post in bytime[r["date"]]:
                if q < 0:
                    assert q == -held[s]
                held[s] += q
                cash += delta
                assert abs(cash - post) < 1e-5
                if scen["limit"] == 1:
                    assert cash >= 0
            assert abs(float(r["cash"]) - cash) < 1e-5
        curve = read(folder / "equity_curve.csv")
        assert len(curve) == info["slots"]
        assert all(held[s] == int(curve[-1][s[3:]]) for s in SYMS)
        assert abs(float(daily[-1]["equity"]) - scen["end"]) < 1e-5
        peak = scen["capital"]
        worst = 0.0
        peak_t = "start"
        trough = ""
        high_t = ""
        for r in curve:
            val = float(r["equity"])
            if val > peak:
                peak = val
                peak_t = r["time"]
            if val / peak - 1 < worst:
                worst = val / peak - 1
                trough = r["time"]
                high_t = peak_t
        assert abs(worst - scen["mdd"]) < 1e-8
        verifies[scen["name"]] = dict(
            fills=len(x), mdd_from=high_t, mdd_to=trough, cash=cash, position=dict(held)
        )
    c = info["scenarios"][0]
    cost = c["fees"] + c["slippage"]
    base = read(run / "cash" / "orders.csv")
    assert c["open"] == 0
    # Same-quantity accounting decomposition with all costs restored, no re-sizing.
    frozen = c["total"] + cost / c["capital"]
    first = (
        sum(
            float(o["qty"]) * float(o["raw"]) * (1 if o["side"] == "SELL" else -1)
            for o in base
        )
        + c["dividends"]
    )
    assert abs(first / c["capital"] - frozen) < 1e-8
    b = read(run / "benchmarks.csv")
    ret = []
    last = {k: c["capital"] for k in b[0] if k != "date"}
    for year in sorted(set(r["date"][:4] for r in b)):
        ends = [r for r in b if r["date"].startswith(year)][-1]
        ret.append(
            dict(year=year, **{k: float(ends[k]) / v - 1 for k, v in last.items()})
        )
        last = {k: float(ends[k]) for k in last}
    rows(run / "by_year.csv", ret)
    save(
        run / "audit.json",
        dict(
            status="PASS",
            scenarios=verifies,
            frozen_gross=frozen,
            cost=cost,
            commission_breakdown={
                key: round(sum(float(r[key]) for r in base), 2)
                for key in ["commission", "platform", "settlement", "sec", "cat", "taf"]
            },
        ),
    )
    print(
        "PASS",
        len(verifies),
        "scenarios",
        verifies["cash"],
        "fixed trades gross",
        frozen,
    )


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
