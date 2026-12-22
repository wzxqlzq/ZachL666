"""Paired changes across predeclared portfolios; this retrospective comparison is exploratory."""

from pathlib import Path
import sys
import json
import shutil
import numpy as np
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.validation.metrics import sharpe, SEED, DRAWS
from studies.cn_cross.validation.pyramid_stats import resample
from studies.cn_cross.ashare.crosscheck import PINS
from studies.cn_cross.ashare.replay import KEYS
from studies.manage import verify
from vnpy_research.reporting import write_json

PARENTS = {
    **PINS,
    "049": "edcfc6f96d7f29e01ab9ed1ce7ed50027aa5a06c1dcf8da017705930fe2b33a5",
}
PAIRS = [
    ("auction", "original"),
    ("guard02", "original"),
    ("guard02", "auction"),
    ("guard05", "auction"),
    ("guard02_slip10", "slip10"),
    ("guard02_cap01", "capacity01"),
    ("guard02_cap03", "capacity03"),
    ("guard02_cap01_slip10", "base_cap01_slip10"),
    ("guard02_cap03_slip10", "base_cap03_slip10"),
]


def calculate(root):
    assert root.resolve().parent == ROOT.resolve() and __debug__
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    for name, sig in PARENTS.items():
        assert seal(ROOT / name)[0] == sig
    results = []
    checks = []
    for path in (ROOT / "047", ROOT / "049"):
        checks += read(path / "checks.csv")
    assert len(checks) == 45 and sum(int(x["days"]) for x in checks) == 45 * 2417
    for k in KEYS:
        returns = {}
        for path in (ROOT / "047", ROOT / "049"):
            with np.load(path / "curves.npz") as z:
                for row in read(path / "accounts.csv"):
                    if row["strategy"] != k:
                        continue
                    name = row["case"]
                    nav = np.r_[INITIAL, z[k + "__" + name]]
                    r = np.diff(nav) / nav[:-1]
                    assert abs(sharpe(r) - float(row["sharpe"])) < 1e-10
                    assert (
                        abs(
                            (nav / np.maximum.accumulate(nav) - 1).min()
                            - float(row["drawdown"])
                        )
                        < 1e-10
                    )
                    if name == "repeat":
                        assert np.array_equal(r, returns["guard02"])
                    returns[name] = r
        for block in (60, 20, 120):
            matrix = np.column_stack(list(returns.values()))
            pulls = dict(zip(returns, resample(matrix, block), strict=True))
            for a, b in PAIRS:
                diff = sharpe(returns[a]) - sharpe(returns[b])
                lo, hi = np.quantile(pulls[a] - pulls[b], [0.025, 0.975])
                results.append(
                    dict(
                        strategy=k,
                        block=block,
                        case_a=a,
                        case_b=b,
                        difference=diff,
                        low=lo,
                        high=hi,
                    )
                )
    write(root / "paired.csv", results)
    write_json(
        root / "pins.json",
        dict(
            parents=PARENTS,
            draws=DRAWS,
            seed=SEED,
            argv=sys.argv,
            checks=len(checks),
            max_error=max(float(x["max_error"]) for x in checks),
        ),
    )
    shutil.copyfile(__file__, root / "compare.py")
    print("paired", len(results), "checks", len(checks), DRAWS, SEED)


if __name__ == "__main__":
    calculate(Path(sys.argv[1]))
