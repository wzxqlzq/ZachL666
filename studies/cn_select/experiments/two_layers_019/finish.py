"""Report, final cross checks and supplementary single-name path results."""

from collections import Counter
from settings import OUT, specs, plan, read, write
from statistics import mean, stdev
from math import sqrt, isclose


def source(n):
    return read(OUT / (n + ".csv"))


summary = source("summary")
allrows = {(r["key"], r["scheme"], r["period"]): r for r in summary}
ex = [r for k in specs for r in read(OUT / k / "exclude.csv")]
assert all(float(r["max_difference"]) < 0.001 for r in ex)
for k in specs:
    for s in ["G111110", *plan["extensions"]] + [
        r["scheme"]
        for r in summary
        if r["key"] == k and r["period"] == "all" and r["main_rank"] == "1"
    ]:
        for period in ["all", "post"]:
            assert {
                r["exclude"]
                for r in ex
                if (r["key"], r["scheme"], r["period"]) == (k, s, period)
            } == {"000792.SZSE", allrows[k, s, "all"]["top_symbol"]}
write(OUT / "exclude.csv", ex)
exmap = {(r["key"], r["scheme"], r["period"], r["exclude"]): r for r in ex}
for t in summary:
    k, s, p = t["key"], t["scheme"], t["period"]
    f = OUT / k / s
    z = [r for r in read(f / "curve.csv.gz") if r["date"] >= t["start"]]
    v = float(t["opening"])
    top = v
    dd = 0
    daily = []
    for r in z:
        e = float(r["equity"])
        daily.append(e / v - 1)
        v = e
        top = max(top, v)
        dd = min(dd, v / top - 1)
    for x, y in [
        (v, t["closing"]),
        (dd, t["drawdown"]),
        (mean(daily) / stdev(daily) * sqrt(252), t["sharpe"]),
        ((v / float(t["opening"])) ** (252 / len(z)) - 1, t["annual"]),
    ]:
        assert isclose(x, float(y), abs_tol=1e-10)
    if p == "post":
        assert t["closing"] == allrows[k, s, "all"]["closing"]
        assert t["opening"] == next(
            q["opening"]
            for q in source("annual")
            if q["key"] == k and q["scheme"] == s and q["year"] == "2022"
        )
gateinfo = []
for k in specs:
    for s in plan["extensions"]:
        if "I" not in s:
            continue
        first = [q for q in read(OUT / k / s / "orders.csv.gz") if q["layer"] == "1"]
        assert all(r["snapshot"] < r["date"] for r in first)
        gateinfo.append(
            dict(
                key=k,
                scheme=s,
                orders=len(first),
                missing=sum(not q["industry"] for q in first),
                first_snapshot=min(q["snapshot"] for q in first),
                last_snapshot=max(q["snapshot"] for q in first),
            )
        )
write(OUT / "gates.csv", gateinfo)
fills = source("add_fills")
assert all(
    r["layer"] == "2" and int(r["shares"]) > 0 and int(r["shares"]) % 100 == 0
    for r in fills
)
actual = Counter(
    (r["scheme"], r["key"], r["date"], r["symbol"], r["shares"]) for r in fills
)
assert len(actual) == len(fills)
for k in specs:
    for s in plan["schemes"] + plan["extensions"]:
        for q in read(OUT / k / s / "orders.csv.gz"):
            if q["layer"] == "2" and int(q["shares"]):
                actual[s, k, q["date"], q["symbol"], q["shares"]] -= 1
assert not any(actual.values())
assert sum(r["scheme"] == "LB" for r in fills) == 331
print(
    "Reconciled",
    len(summary),
    "periods",
    len(ex) // 2,
    "stock-exclusion replays",
    len(fills),
    "second fills",
    gateinfo,
)
