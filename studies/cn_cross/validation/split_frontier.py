"""Exploratory paired comparisons at the capital frontier after observing ranks."""

import sys
import json
from pathlib import Path
import numpy as np
from studies.manage import verify
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.validation.pyramid_stats import resample, PERIODS
from studies.cn_cross.validation.metrics import sharpe
from studies.cn_cross.experiments.funding import exclusive


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    dest = root / "tables"
    result = []
    ranks = {
        (r["case"], r["group"]): r["mode"]
        for r in read(dest / "ranking.csv")
        if r["rank"] == "1"
    }
    for k in "ABCDEF":
        a = ranks[k, "grid"]
        b = ranks[k, "grid20"]
        paths = [
            (a, b),
            (a, "UH22"),
            (a, "US"),
            (a, "N" + a[1::2]),
            ("G111101", "G101001"),
            ("G111101", "G101101"),
            ("G101101", "G101001"),
            ("G111110", "G111101"),
            ("G101110", "G101101"),
        ]
        values = {}
        for m in sorted(set(sum((list(v) for v in paths), []))):
            with np.load(root / "daily" / f"{k}_{m}.npz") as q:
                v = np.r_[INITIAL, q["nav"]]
                values[m] = np.diff(v) / v[:-1]
        for period, i in PERIODS:
            with exclusive():
                samples = {
                    q: dict(
                        zip(
                            values,
                            resample(np.column_stack(list(values.values()))[i:], q),
                            strict=True,
                        )
                    )
                    for q in (20, 60, 120)
                }
            for x, y in dict.fromkeys(paths):
                diff = sharpe(values[x][i:]) - sharpe(values[y][i:])
                item = dict(case=k, period=period, trial=x, base=y, delta=diff)
                for q, t in samples.items():
                    item[f"low{q}"], item[f"high{q}"] = np.quantile(
                        t[x] - t[y], [0.025, 0.975]
                    )
                result.append(item)
    write(dest / "frontier.csv", result)
    print(len(result))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
