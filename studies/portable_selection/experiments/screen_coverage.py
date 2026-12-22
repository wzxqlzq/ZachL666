"""Require matching raw price and reported total share capital on each dated cross-section."""

import gzip
import json
import sys
from pathlib import Path
from hashlib import sha256
import numpy as np
from .common import guard, read, write, seal
from .panel import raw
from .compare import PIN
from .screen_dates import PIN19
from .screen_data import PICK_PIN
from .screen import gates

PIN20 = "8323fbc4816019181f5a6a7269861027f04a39f4c44a5575859d596f4cfabdb7"


def check(root, storage):
    guard(root)
    for k, h in [("002", PIN), ("017", PICK_PIN), ("019", PIN19), ("020", PIN20)]:
        assert seal(storage / k) == h
    meta, bars = raw(storage / "001")
    with np.load(storage / "002/WIDE.npz") as z:
        start = z["starts"]
        valid = z["all_eligible"]
        inside = z["bridge_eligible"]
    with np.load(storage / "017/features.npz") as z:
        f = gates(dict(z))
    cap = np.zeros(valid.shape)
    idx = {s: i for i, s in enumerate(meta["names"])}
    history = np.array([bool(d) and d <= meta["days"][-1] for d in meta["ended"]])
    logs = read(storage / "020/caps.csv")
    assert len(logs) == len(start) == 498
    rows = []
    for i, row in enumerate(logs):
        d = row["day"]
        assert d == meta["days"][start[i] - 1]
        x = gzip.decompress((storage / row["src"] / (d + ".json.gz")).read_bytes())
        assert sha256(x).hexdigest() == row["sha"]
        if i < 52:
            assert int(row["n"]) == 0
            continue
        data = json.loads(x)["result"]
        assert (
            int(row["pages"]) == 1
            and int(row["n"]) == len(data["data"]) == data["count"]
        )
        seen = set()
        mismatch = badprice = noshare = 0
        for r in data["data"]:
            code, market = r["SECUCODE"].split(".")
            s = code + {"SH": ".SSE", "SZ": ".SZSE"}.get(market, "")
            if s not in idx or not valid[i, idx[s]]:
                continue
            j = idx[s]
            assert r["TRADE_DATE"][:10] == d and j not in seen
            seen.add(j)
            c = r["CLOSE_PRICE"] or 0
            shares = r["TOTAL_SHARES"] or 0
            val = r["TOTAL_MARKET_CAP"] or 0
            if abs(bars[start[i] - 1, j]["c"] / 100 - c) > 0.0001:
                badprice += 1
            elif min(shares, val) <= 0:
                noshare += 1
            elif abs(val - c * shares) > max(1.0, val * 1e-7):
                mismatch += 1
            else:
                cap[i, j] = val
        result = dict(
            day=d, seen=len(seen), price=badprice, shares=noshare, basis=mismatch
        )
        for label, mask in [
            ("all", valid[i]),
            ("in", inside[i]),
            ("ended", valid[i] & history),
            ("ongoing", valid[i] & ~history),
            ("cash", valid[i] & f["amount"][i]),
            ("gates", valid[i] & f["allgates"][i]),
        ]:
            result[label] = int(mask.sum())
            result[label + "_seen"] = int((mask & (cap[i] > 0)).sum())
            result[label + "_big"] = int((mask & (cap[i] > 2e10)).sum())
        rows.append(result)
    print({k: sum(x[k] for x in rows) for k in rows[0] if k != "day"})
    print(rows[0], rows[-1])
    write(root / "coverage.csv", rows)
    np.savez_compressed(root / "market.npz", cap=cap)


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))
