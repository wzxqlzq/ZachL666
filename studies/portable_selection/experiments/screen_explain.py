"""What did the 2018-start original portfolio own that the suggested gates exclude?"""

import sys
import gzip
import csv
from bisect import bisect_right
from pathlib import Path
from math import fsum
import numpy as np
from .common import guard, seal, read, write
from .compare import PIN
from .screen_review import VERIFY
from .screen import gates


def explain(root, storage):
    guard(root)
    for k in ("017", "023", "024", "027"):
        assert seal(storage / k) == VERIFY[k]
    assert seal(storage / "002") == PIN
    with np.load(storage / "002/WIDE.npz") as z:
        idx = {s: i for i, s in enumerate(z["names"])}
        live = z["all_eligible"]
        weeks = list(z["days"][z["starts"]])
    with np.load(storage / "017/features.npz") as z:
        g = gates(dict(z))
    with np.load(storage / "023/market.npz") as z:
        cap = z["cap"]
    picks = {
        r["week"]: set(r["selected"].split(","))
        for r in read(storage / "024/choices.csv")
        if r["universe"] == "CSI" and r["selected"]
    }
    assert len(picks) == 446

    def which(s, d):
        i = bisect_right(weeks, d) - 1
        assert s in picks[weeks[i]]
        return i, idx[s]

    raw = [which(s, d) for d, ss in picks.items() for s in ss]
    out = []
    with np.load(storage / "027/nav.npz") as nav:
        for mode in ("auction", "guard02"):
            tag = "base__CSI__" + mode
            with gzip.open(
                storage / "027" / (tag + "_orders.csv.gz"), "rt", encoding="utf-8-sig"
            ) as f:
                signals = {
                    (x["day"], x["symbol"]): x["signal"]
                    for x in csv.DictReader(f)
                    if x["side"] == "BUY" and int(x["qty"])
                }
            trades = [x for x in read(storage / "027/trades.csv") if x["tag"] == tag]
            assert len(trades) == len(signals)
            pnl = np.array([float(x["net"]) for x in trades])
            assert abs(fsum(pnl) - (nav[tag][-1] - 1e7)) < 1e-5
            pos = [which(x["symbol"], signals[x["entry"], x["symbol"]]) for x in trades]
            for key, mask in [
                ("cash", g["amount"]),
                ("visible", cap > 0),
                ("size", cap > 2e10),
                ("sizecash", (cap > 2e10) & g["amount"]),
                ("band", g["band"]),
                ("sizegates", (cap > 2e10) & g["allgates"]),
            ]:
                mask = live & mask
                ok = np.array([mask[ix] for ix in pos])
                out.append(
                    dict(
                        case=mode,
                        arm=key,
                        n=len(raw),
                        passed=sum(int(mask[ix]) for ix in raw),
                        buys=len(pos),
                        kept=int(ok.sum()),
                        passed_net=fsum(pnl[ok]) / 1e4,
                        other_net=fsum(pnl[~ok]) / 1e4,
                        total=fsum(pnl) / 1e4,
                    )
                )
    write(root / "traced.csv", out)
    for r in out:
        print(*r.values())


if __name__ == "__main__":
    explain(*map(Path, sys.argv[1:]))
