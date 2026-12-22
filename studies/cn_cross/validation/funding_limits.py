"""Descriptive paired intervals for an exploratory extension after seeing the main grid."""

import csv
import json
from io import StringIO
from pathlib import Path
import sys
from zipfile import ZipFile
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import INITIAL, read, write
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.pyramid_report import PORTFOLIO
from studies.cn_cross.experiments.funding_report import LABEL
from studies.cn_cross.validation.metrics import sharpe, BLOCKS
from studies.cn_cross.validation.pyramid_stats import resample, PERIODS
from studies.cn_cross.validation.funding_stats import scaled
from studies.cn_cross.validation.refill import check


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    spec = json.loads((root / "design.json").read_bytes())
    bundle = ROOT / spec["parent"] / "CSI300_funding.zip"
    assert digest(bundle) == spec["pin"]
    scores = {(x["case"], x["mode"]): x for x in read(root / "tables/caps.csv")}
    modes = ["FS100", "FP100", "cap20", "FP050", "FP025", "limit050", "limit025"]
    plans = {**LABEL, "limit050": "0.5% · 买入限20%", "limit025": "0.25% · 买入限20%"}
    days = json.loads((root / "inputs.json").read_bytes())["days"][120:]
    results = []
    with ZipFile(bundle) as z:
        for k in "DCABEF":
            columns = []
            for m in modes:
                if m.startswith("limit"):
                    records = read(root / "accounts" / (m + k) / "equity_curve.csv")
                else:
                    records = list(
                        csv.DictReader(
                            StringIO(
                                z.read(f"accounts/{m}/{k}/equity_curve.csv").decode(
                                    "utf-8-sig"
                                )
                            )
                        )
                    )
                assert [x["time"][:10] for x in records] == days
                levels = np.array([INITIAL] + [float(x["equity"]) for x in records])
                columns.append(np.diff(levels) / levels[:-1])
            for p, i in PERIODS:
                r = np.column_stack(columns)[i:]
                ratios = sharpe(r)
                for m, val in zip(modes, ratios, strict=True):
                    check(val, scores[k, m][p + "sharpe"])
                samples = {b: resample(r, b) for b in BLOCKS}
                for tag in ["050", "025"]:
                    x = "limit" + tag
                    for y in ["FP" + tag, "cap20", "FS100", "FP100"]:
                        a, b = modes.index(x), modes.index(y)
                        vols = r[:, [a, b]].std(axis=0, ddof=1)
                        left, right = [
                            scaled(r[:, j], min(vols) / vol)
                            for j, vol in zip([a, b], vols, strict=True)
                        ]
                        row = dict(
                            case=k,
                            portfolio=PORTFOLIO[k],
                            trial=x,
                            base=y,
                            plan=plans[x],
                            control=plans[y],
                            period=p,
                            delta=ratios[a] - ratios[b],
                            equal=left["annual"] - right["annual"],
                        )
                        for length, vals in samples.items():
                            row["low" + str(length)], row["high" + str(length)] = (
                                np.quantile(vals[a] - vals[b], [0.025, 0.975])
                            )
                        results.append(row)
    write(root / "tables/intervals.csv", results)
    for p, _ in PERIODS:
        subset = [
            x
            for x in results
            if x["trial"] == "limit050" and x["base"] == "FP050" and x["period"] == p
        ]
        print(
            p,
            len(subset),
            sum(r["low60"] > 0 for r in subset),
            sum(r["equal"] > 0 for r in subset),
            subset[0],
        )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
