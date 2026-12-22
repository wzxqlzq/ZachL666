"""Include cash refusals when counting the tighter of the two theoretical limits."""

from collections import defaultdict
import csv
import json
import sys
from pathlib import Path
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.validation.refill import Inputs
from studies.cn_cross.experiments.replay import ROOT
from studies.manage import verify


def run(root, data):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    v = Inputs(root, data)
    dest = []
    legs = defaultdict(int)
    with (root / "audit/legs.csv").open(encoding="utf-8-sig", newline="") as f:
        for leg in csv.DictReader(f):
            legs[leg["mode"], leg["case"], leg["binding"]] += 1
    spec = json.loads((root / "design.json").read_bytes())
    for m, z in spec["policies"].items():
        for k in spec["pools"]:
            folder = root / "accounts" / m / k
            orders = []
            for o, s in zip(
                read(folder / "orders.csv"), read(folder / "signals.csv"), strict=True
            ):
                if o["side"] != "BUY" or o["status"] not in ("FILLED", "REJECTED"):
                    continue
                day = o["time"][:10]
                i, j = v.ix[o["signal_time"][:10]], v.ix[day]
                dist = float(s["stop_distance"])
                events = v.events[o["symbol"]]
                for tick in range(i + 1, j + 1):
                    if tick in events:
                        dist *= float(events[tick]["multiplier"])
                price = float(o["open_price"]) * 1.0005
                orders.append(
                    (
                        day,
                        z["risks"][0] * price <= z["caps"][0] * dist,
                        int(o["filled"]),
                        o["reason"] in ("insufficient_cash", "cash_limited"),
                    )
                )
            if z["step"]:
                for x in read(folder / "adds.csv"):
                    if x["reason"] not in ("cash", "limit", "filled"):
                        continue
                    j = int(x["layer"]) - 1
                    orders.append(
                        (
                            x["day"],
                            z["risks"][j] * float(x["fill"])
                            <= z["caps"][j] * 2 * float(x["atr"]),
                            int(x["qty"]),
                            int(x["cash_qty"]) < int(x["risk_qty"]),
                        )
                    )
            for p, d in [("all", "2017-01-03"), ("post", "2022-01-01")]:
                a = [(flag, q, cash) for day, flag, q, cash in orders if day >= d]
                r = sum(flag for flag, _, _ in a)
                actual = sum(q > 0 for _, q, _ in a)
                hit = sum(q > 0 and flag for flag, q, _ in a)
                if p == "all":
                    assert (
                        legs[m, k, "risk"] == hit and legs[m, k, "fund"] == actual - hit
                    )
                dest.append(
                    dict(
                        mode=m,
                        case=k,
                        period=p,
                        orders=len(a),
                        risk=r,
                        fund=len(a) - r,
                        risk_share=r / len(a),
                        cash_zero=sum(q == 0 and c for _, q, c in a),
                        cash_partial=sum(q > 0 and c for _, q, c in a),
                        fills=actual,
                        risk_fills=hit,
                        fund_fills=actual - hit,
                    )
                )
    write(root / "orders_limits.csv", dest)
    print(len(dest))
    print(
        {
            key: sum(r[key] for r in dest if r["mode"] == "D" and r["period"] == "all")
            for key in (
                "orders",
                "risk",
                "fund",
                "cash_zero",
                "cash_partial",
                "fills",
                "risk_fills",
                "fund_fills",
            )
        }
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
