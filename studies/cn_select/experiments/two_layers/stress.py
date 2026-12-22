"""Real path replays with a single stock veto, not static profit subtraction."""

import sys
from settings import read, write, OUT, plan
from replay import run
from check import check
from metrics import metrics

key = sys.argv[1]
states = {
    r["scheme"]: r
    for r in read(OUT / "summary.csv")
    if r["key"] == key and r["period"] == "all"
}
targets = ["G111110", *plan["extensions"]]
targets.extend(
    s for s in plan["schemes"] if s not in targets and states[s]["main_rank"] == "1"
)
rows = []
for scheme in targets:
    for code in sorted({"000792.SZSE", states[scheme]["top_symbol"]}):
        base = run(key, scheme, code)
        v, orders, sales = check(key, scheme, code)
        err = max(
            max(abs(q[1] - t["equity"]), abs(q[2] - t["cash"]))
            for q, t in zip(v, base["curve"], strict=True)
        )
        assert err <= 0.001 and all(t["symbol"] != code for t in base["trades"])
        assert [(d, s, j, n) for d, s, j, n, *_ in orders] == [
            (q["date"], q["symbol"], q["layer"], q["shares"]) for q in base["orders"]
        ]
        assert [(d, s, n) for d, s, _, n, _ in sales] == [
            (q["date"], q["symbol"], q["shares"]) for q in base["sales"]
        ]
        for period in ("all", "post"):
            row = metrics(key, scheme, base["curve"], period)
            row.update(
                exclude=code,
                is_largest=int(code == states[scheme]["top_symbol"]),
                max_difference=err,
            )
            rows.append(row)
        print(key, scheme, code, err)
write(OUT / key / "exclude.csv", rows)
