"""Reconcile positions and ledger independently of order generation for 006 and 007."""

import json, sys, collections
from pathlib import Path
from datetime import datetime, date, timedelta
import polars as pl
from ..experiments.market import SYMS, NY, rows
from ..experiments.opt_market import EXTRA, sha
from ..experiments.report import table
from ..experiments.fees import fees


def audit(run):
    for path, h in json.load((run / "source.json").open()).items():
        assert sha(run / "code" / path) == h
    for path, h in json.load((run / "external_sha256.json").open()).items():
        assert sha(run / "cache" / path) == h
    closes = {}
    hourlies = {}
    for s in SYMS + EXTRA:
        for tf, store in [("1d", closes), ("1h", hourlies)]:
            if s in SYMS:
                j = json.load(
                    (run.parent / "reference/us_v1" / (s + "." + tf + ".json")).open()
                )["chart"]["result"][0]
                v = j["indicators"]["quote"][0]
                for i, ts in enumerate(j["timestamp"]):
                    t = datetime.fromtimestamp(ts, NY)
                    if tf == "1d":
                        store[s, t.date().isoformat()] = round(
                            v["close"][i] or j["meta"]["regularMarketPrice"], 4
                        )
                    elif v["open"][i] and v["volume"][i]:
                        store[s, str(t)] = [
                            round(v[k][i], 4) for k in ("open", "high", "low", "close")
                        ]
            else:
                for fp in (run / "cache").glob(s[3:] + ".*/" + tf + "/*.parquet"):
                    for ts, o, h, l, c, v in (
                        pl.read_parquet(fp)
                        .select("stamp", "open", "high", "low", "close", "volume")
                        .iter_rows()
                    ):
                        if not v:
                            continue
                        t = datetime.fromtimestamp(ts, NY)
                        if tf == "1d":
                            store[s, t.date().isoformat()] = round(c, 4)
                        else:
                            store[s, str(t)] = [round(k, 4) for k in (o, h, l, c)]
    eligible = {}
    if (run / "eligible.csv").exists():
        for r in table(run / "eligible.csv"):
            top = set(sorted(SYMS + EXTRA, key=lambda s: (-float(r[s]), s))[:4])
            assert top == set(r["top4"].split())
            eligible[r["date"]] = top
    tests = table(run / "main.csv")
    if (run / "selection.csv").exists():
        for r in table(run / "selection.csv"):
            r["tag"] = r["pool"] + "_" + r["tag"]
            tests.append(r)
    metrics = []
    for case in tests:
        tag = case["tag"]
        path = run / tag
        balance = 60000.0
        held = collections.Counter()
        levels = collections.Counter()
        byday = collections.defaultdict(list)
        peak = 0
        buymax = 0
        single = 0
        total_interest = 0
        pending = 0
        prev = None
        orders = table(path / "orders.csv")
        assert len(orders) == int(case["fills"])
        for row in orders:
            byday[row["time"][:10]].append(row)
        income = collections.Counter()
        if (path / "income.csv").exists():
            for i in table(path / "income.csv"):
                income[i["date"]] += float(i["amount"])
        for d in table(path / "daily.csv"):
            t = d["date"]
            day = date.fromisoformat(t)
            if prev:
                free = balance + pending
                while prev < day:
                    charge = max(0, -free) * 0.048 / 360
                    pending += charge
                    total_interest += charge
                    prev += timedelta(days=1)
                    if prev.day == 1:
                        free -= pending
                        pending = 0
            assert abs(total_interest - float(d["interest"])) < 1e-5
            balance += income[t]
            for o in byday[t]:
                s = o["symbol"]
                n = int(o["qty"])
                sign = 1 if o["side"] == "BUY" else -1
                assert n > 0 and datetime.fromisoformat(
                    o["time"]
                ) - datetime.fromisoformat(o["source"]) == timedelta(hours=1)
                assert hourlies[s, o["source"]][1:] == [
                    float(o[k]) for k in ("high", "low", "close")
                ]
                price = hourlies[s, o["time"]][0]
                assert price == float(o["raw"])
                p = price * (1 + sign * 0.0005)
                cost = sum(fees(day, n, p * n, o["side"]).values())
                assert (
                    abs(cost - float(o["fees"])) < 1e-7
                    and abs(p - float(o["fill"])) < 1e-6
                )
                assert levels[s] == int(o["layer_before"])
                if sign > 0:
                    if (
                        tag
                        in (
                            "leaders_free",
                            "leaders_100",
                            "leaders_75",
                            "rank20",
                            "risk075",
                            "risk05",
                            "rank20max4",
                            "risk754",
                            "rankhalf4",
                        )
                        and (run / "eligible.csv").exists()
                        and not held[s]
                    ):
                        assert s in eligible[t]
                    levels[s] += 1
                else:
                    assert held[s] == n
                    levels[s] = 0
                held[s] += sign * n
                assert (
                    sum(levels.values()) == int(o["layers"]) <= 10
                    and max(levels.values()) <= 4
                )
                peak = max(peak, sum(x > 0 for x in held.values()))
                balance -= sign * p * n + cost
                assert abs(balance - float(o["cash"])) < 1e-5
                if sign > 0:
                    eq = float(o["before"]) - cost - abs(p - price) * n
                    buymax = max(buymax, 1 - balance / eq)
                    single = max(single, price * held[s] / eq)
            assert abs(balance - float(d["cash"])) < 1e-5
            mtm = balance + sum(v * closes[s, t] for s, v in held.items())
            assert abs(mtm - float(d["equity"])) < 1e-5, (tag, t, mtm, d)
            prev = day
        assert abs(mtm - float(case["end"])) < 1e-6
        assert buymax <= 2.000001
        if tag.startswith(("leaders_", "raw_")):
            assert peak <= 4
            if tag.endswith("_75"):
                assert single <= 0.750001
            if tag.endswith("_100"):
                assert single <= 1.000001
        if tag == "stock75":
            assert single <= 0.750001
        if tag in ("rank20max4", "risk754", "rankhalf4"):
            assert peak <= 4
        metrics.append(
            dict(
                tag=tag,
                orders=len(orders),
                peak_stocks=peak,
                peak_buy=buymax,
                peak_single_buy=single,
                total_interest=total_interest,
                status="PASS",
            )
        )
    if (run / "equal14").exists():
        eq = table(run / "equal14/orders.csv")
        series = table(run / "equal14/daily.csv")
        assert len(eq) == 14
        for row in series:
            amt = sum(int(o["qty"]) * closes[o["symbol"], row["date"]] for o in eq)
            assert abs(amt + float(row["cash"]) - float(row["equity"])) < 1e-5
    print(run.name, "PASS", len(metrics), sum(m["orders"] for m in metrics))
    return metrics


if __name__ == "__main__":
    results = [(Path(p), audit(Path(p))) for p in sys.argv[1:]]
    for path, values in results:
        rows(path / "ledger_check.csv", values)
