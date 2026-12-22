"""Matched fill and equity diagnostics when the risk rate is halved."""

from pathlib import Path
from collections import defaultdict
import csv
import sys
import json
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import write, read
from studies.manage import verify


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert json.loads((root / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    pairs = [
        ("Q25", "H25"),
        ("Q50", "D"),
        ("Q75", "H75"),
        ("Q10", "H10"),
        ("D", "J"),
        ("D", "G"),
        ("D20", "D"),
    ]
    fills = defaultdict(dict)
    masks = {a for pair in pairs for a in pair}
    with (root / "audit/legs.csv").open(encoding="utf-8-sig", newline="") as f:
        for x in csv.DictReader(f):
            if x["mode"] in masks:
                key = x["day"], x["symbol"], int(x["layer"])
                bucket = fills[x["mode"], x["case"]]
                assert key not in bucket
                bucket[key] = x
    rows = []
    diff = []
    for a, b in pairs:
        for k in "ABCDEF":
            left, right = fills[a, k], fills[b, k]
            data = []
            for d, s, j in sorted(set(left) | set(right)):
                x = left.get((d, s, j))
                y = right.get((d, s, j))
                q1 = int(x["qty"]) if x else 0
                q2 = int(y["qty"]) if y else 0
                if q1 != q2:
                    data.append(
                        dict(
                            case=k,
                            trial=a,
                            base=b,
                            day=d,
                            symbol=s,
                            layer=j,
                            qty1=q1,
                            qty2=q2,
                            atrp=(x or y)["atrp"],
                            binding1=x["binding"] if x else "",
                            binding2=y["binding"] if y else "",
                        )
                    )
            u, v = [
                read(root / "accounts" / m / k / "equity_curve.csv") for m in (a, b)
            ]
            divergent = [
                x["time"][:10]
                for x, y in zip(u, v, strict=True)
                if x["equity"] != y["equity"]
            ]
            if not data:
                assert not divergent
            rows.append(
                dict(
                    case=k,
                    trial=a,
                    base=b,
                    diff_days=len(divergent),
                    different=len(data),
                    first=data[0]["day"] if data else "",
                    stock=data[0]["symbol"] if data else "",
                    qty1=data[0]["qty1"] if data else 0,
                    qty2=data[0]["qty2"] if data else 0,
                    first_atrp=data[0]["atrp"] if data else 0,
                )
            )
            diff.extend(data)
    write(root / "trace.csv", rows)
    write(root / "differences.csv", diff)
    print(len(rows), len(diff))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
