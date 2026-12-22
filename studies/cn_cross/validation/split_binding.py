"""Count identical paths by axis, conditional binding rates and aggregate factor results."""

from pathlib import Path
from hashlib import sha256
from collections import defaultdict
from itertools import product
import sys
import json
import numpy as np
from studies.manage import verify
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.validation.split_factors import FACTORS
from studies.cn_cross.strategies.split import G
from studies.cn_cross.validation.split_stats import first


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    dest = root / "tables"
    scores = {
        (x["case"], x["mode"], x["period"]): x for x in read(dest / "metrics.csv")
    }
    trades = {(x["case"], x["mode"]): x for x in read(root / "trades.csv")}
    cost = {(x["case"], x["mode"]): x for x in read(dest / "cost.csv")}
    tables = defaultdict(list)
    for k in "ABCDEF":
        signatures = {}
        for m in G:
            with np.load(root / "daily" / f"{k}_{m}.npz") as a:
                signatures[m] = sha256(
                    a["nav"].tobytes() + a["turnover"].tobytes()
                ).hexdigest()
        for j, (f, lo, hi) in enumerate(FACTORS, 1):
            pairs = [(m, m[:j] + "1" + m[j + 1 :]) for m in G if m[j] == "0"]
            if j == 6:
                pairs = [(b, a) for a, b in pairs]
                lo, hi = hi, lo
            d = dict(
                case=k,
                factor=f,
                change=lo + "→" + hi,
                identical=sum(signatures[a] == signatures[b] for a, b in pairs),
            )
            for key in ("annual", "sharpe", "drawdown"):
                d[key] = np.mean(
                    [
                        float(scores[k, b, "all"][key])
                        - float(scores[k, a, "all"][key])
                        for a, b in pairs
                    ]
                )
            for key in (
                "first_weight",
                "add_weight",
                "usage",
                "effective",
                "reject",
                "tail",
            ):
                d[key] = np.mean(
                    [
                        float(trades[k, b][key]) - float(trades[k, a][key])
                        for a, b in pairs
                    ]
                )
            tables["axis"].append(d)
        for i, leg in enumerate(("first", "add")):
            for bits in product("01", repeat=3):
                fields = "".join(bits)
                group = [m for m in G if m[1 + i :: 2] == fields]
                assert len(group) == 8
                v = G[group[0]]
                count = sum(int(trades[k, m][leg + "_count"]) for m in group)
                record = dict(
                    case=k,
                    leg=leg,
                    params=fields,
                    cap=v["caps"][i],
                    risk_limit=v["risks"][i],
                    stop=v["stops"][i],
                    boundary=v["risks"][i] / (v["caps"][i] * v["stops"][i]),
                    fills=count,
                )
                for key in ("bind", "weight", "risk", "cut"):
                    record[key] = (
                        sum(
                            float(trades[k, m][leg + "_" + key])
                            * int(trades[k, m][leg + "_count"])
                            for m in group
                        )
                        / count
                    )
                tables["limits"].append(record)
        full = [m for m in G if int(scores[k, m, "all"]["eligible"])]
        gain = 0
        for m in G:
            base = first(m)
            gain += float(scores[k, m, "all"]["sharpe"]) > float(
                scores[k, base, "all"]["sharpe"]
            )
        tables["coverage"].append(
            dict(
                case=k,
                configs=len(G),
                distinct=len(set(signatures.values())),
                eligible=len(full),
                eligible_distinct=len({signatures[m] for m in full}),
                better=gain,
                stress_pass=sum(float(cost[k, m]["drawdown"]) >= -0.30 for m in G),
            )
        )
    for f, items in tables.items():
        write(dest / (f + ".csv"), items)
    print(tables["coverage"])


if __name__ == "__main__":
    run(Path(sys.argv[1]))
