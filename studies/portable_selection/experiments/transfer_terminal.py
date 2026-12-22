"""Identify the terminal action in the 13% exit variant and repeat at the last price."""

import sys
from pathlib import Path
import numpy as np
from .transfer_replay import Experiment, BOOKS, POOLS, MODES
from .transfer_stats import value
from .common import write, seal

PIN = "00d6a2e1a5931376b352e0dd3cf2cc548771128fc71d49b8463a4f85c9cb8b74"


def main(root, storage, data):
    e = Experiment(root, storage, data)
    assert seal(storage / "053") == PIN
    specs = [(k + "_trail13", a, m) for k in BOOKS for a in POOLS for m in MODES]
    with np.load(storage / "053/curves.npz") as old:
        for k, a, m in specs:
            tag = f"base_0_{a}_{k}_{m}"
            e.replay(k, a, m)
            assert np.array_equal(e.curves[tag], old[tag])
    assert len(e.claims) == 12
    items = {x["symbol"] for x in e.claims}
    print("observed", items, e.claims[0])
    observed = list(e.claims)
    for r in observed:
        row = e.terminal[r["end_exclusive"]][r["symbol"]]
        assert float(row.get("recovery") or 0) == r["price"]
    for s in items:
        row = next(
            t
            for schedule in e.terminal.values()
            for t in schedule.values()
            if t["symbol"] == s
        )
        quotes = e.v.px[s][: e.v.ix[row["end_exclusive"]]]
        price = float(quotes[np.flatnonzero(quotes[:, 4])[-1], 3])
        print("alternative", s, price)
        row.update(
            terminal_type="last_price_sensitivity",
            recovery=str(price),
            ratio="1",
            successor_open=str(price),
        )
    e.events["last"] = e.events["base"]
    e.markets["last"] = e.markets["base"]
    rows = []
    for k, a, m in specs:
        e.replay(k, a, m, scenario="last")
        for s in ("base", "last"):
            tag = f"{s}_0_{a}_{k}_{m}"
            (r,) = [v for v in e.claims if v["tag"] == tag]
            rows.append(
                dict(
                    strategy=k, pool=a, case=m, scenario=s, **r, **value(e.curves[tag])
                )
            )
    write(root / "terminal_test.csv", rows)
    e.finish()


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
