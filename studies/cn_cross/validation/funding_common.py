"""Additional matched-day check for concentration of cash portfolios."""

import json
from pathlib import Path
import sys
import numpy as np
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.validation.pyramid_stats import PERIODS
from studies.manage import verify


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    rows = []
    for k in "ABCDEF":
        modes = [
            "FP100",
            "FP075",
            "FP050",
            "FP035",
            "FP025",
            "FP0125",
            "cap20",
            "cap30",
            "cap40",
            "taper",
            "FS100",
        ]
        paths = {}
        for m in modes:
            with np.load(root / "audit" / f"{m}_{k}.npz") as data:
                paths[m] = {
                    key: data[key]
                    for key in ("gross", "names", "effective", "weight", "weight3")
                }
        for base in ["FP100", "FP050", "FS100"]:
            for m, a in paths.items():
                if m == base:
                    continue
                b = paths[base]
                for p, i in PERIODS:
                    for level in (0.0, 0.8):
                        common = (a["gross"] > level) & (b["gross"] > level)
                        common[:i] = False
                        if not common.any():
                            continue
                        r = dict(
                            case=k,
                            period=p,
                            trial=m,
                            base=base,
                            level=level,
                            days=sum(common),
                            share=common[i:].mean(),
                        )
                        for field in b:
                            for label, d in [("trial", a), ("base", b)]:
                                r[label + "_" + field] = d[field][common].mean()
                            r[field] = r["trial_" + field] - r["base_" + field]
                        r["improved"] = (
                            a["effective"][common] > b["effective"][common] + 1e-8
                        ).mean()
                        r["worse"] = (
                            a["effective"][common] + 1e-8 < b["effective"][common]
                        ).mean()
                        rows.append(r)
    write(root / "tables/common.csv", rows)
    print(len(rows))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
