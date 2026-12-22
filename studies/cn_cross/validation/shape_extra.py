"""Retrospective selection within 20 shapes. Paired contrasts against fixed references."""

import sys
import json
from pathlib import Path
from zipfile import ZipFile
from io import BytesIO
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.shape import PIN
from studies.cn_cross.experiments.dual import frozen
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.validation.front_compare import rows
from studies.cn_cross.validation.front_stats import get
from studies.cn_cross.validation.front_shape import MODES
from studies.cn_cross.validation.pyramid_stats import PERIODS, resample
from studies.cn_cross.validation.metrics import performance, sharpe


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    bundle = ROOT / "020/CSI300_front.zip"
    assert digest(bundle) == PIN
    dest = root / "tables"
    ss = {(r["case"], r["mode"], r["period"]): r for r in read(dest / "metrics.csv")}
    pairs = []
    splits = []
    with ZipFile(bundle) as z, frozen("016") as old:
        ss.update(
            {
                (r["case"], r["mode"], r["period"]): r
                for r in rows(z, "tables/metrics.csv")
            }
        )
        for k in "ABCDEF":
            pre = {}
            returns = {}
            for m in MODES + ["FS100", "US", "FLB"]:
                if m == "FS100":
                    with np.load(BytesIO(old.read(f"audit/{m}_{k}.npz"))) as a:
                        values = a["nav"]
                else:
                    f = f"accounts/{m}/{k}/daily.csv.gz"
                    data = get(root / f) if m in MODES else rows(z, f)
                    values = [float(x["nav"]) for x in data]
                nav = np.r_[INITIAL, values]
                ret = np.diff(nav) / nav[:-1]
                returns[m] = ret
                if m in MODES:
                    pre[m] = performance(nav[:1218], ret[:1217])
                for p, i in PERIODS:
                    assert abs(sharpe(ret[i:]) - float(ss[k, m, p]["sharpe"])) < 1e-10
            valid = [m for m in MODES if pre[m]["drawdown"] >= -0.3]
            chosen = max(valid, key=lambda m: pre[m]["sharpe"])
            after = sorted(MODES, key=lambda m: -float(ss[k, m, "post"]["sharpe"]))
            splits.append(
                dict(
                    case=k,
                    chosen=chosen,
                    eligible=len(valid),
                    pre=pre[chosen]["sharpe"],
                    pre_dd=pre[chosen]["drawdown"],
                    rank=1 + after.index(chosen),
                    post=ss[k, chosen, "post"]["sharpe"],
                    post_dd=ss[k, chosen, "post"]["drawdown"],
                    best=after[0],
                    single=ss[k, "US", "post"]["sharpe"],
                    legacy=ss[k, "FS100", "post"]["sharpe"],
                )
            )
            trials = ["U218", "L218", "L415", "L418"]
            bases = ["U215", "L215", "US", "FLB", "FS100"]
            keys = trials + bases
            for p, i in PERIODS:
                with exclusive():
                    sample = resample(
                        np.stack([returns[m][i:] for m in keys], axis=1), 60
                    )
                for m in trials:
                    for b in bases:
                        lo, hi = np.quantile(
                            sample[keys.index(m)] - sample[keys.index(b)],
                            [0.025, 0.975],
                        )
                        diff = float(ss[k, m, p]["sharpe"]) - float(
                            ss[k, b, p]["sharpe"]
                        )
                        pairs.append(
                            dict(
                                case=k,
                                period=p,
                                trial=m,
                                base=b,
                                sharpe=diff,
                                low60=lo,
                                high60=hi,
                            )
                        )
    assert len(pairs) == 240 and len(splits) == 6
    write(dest / "references.csv", pairs)
    write(dest / "split.csv", splits)
    print(len(pairs), len(splits))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
