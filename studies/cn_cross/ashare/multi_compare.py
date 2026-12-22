"""Independent resampling, trade attribution and ranks for the original six accounts."""

from itertools import combinations
from pathlib import Path
import sys
import shutil
import json
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.validation.metrics import DRAWS, SEED
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from .paired import KEYS, MECHANISMS, ROOT, write_json
from .retest import PIN062
from .multi import getbench

HIGH = (
    "sharpe annual sortino mar calmar36 omega ir alpha treynor up_capture roll_p10 roll_median roll_min roll_positive win_rate payoff pf expectancy mean_r mean_r_ex_top3 pf_ex_top3 exit_gap_mean exit_tail_mean mean_effective 2022_sharpe 2025_sharpe"
).split()
LOW = (
    "mdd ulcer downside vol cvar95 var95 worst_loss underwater_max underwater_share trough_to_back peak_to_back roll_worst_dd down_capture turnover max_top1 max_loss_streak top3_share"
).split()
BOOT = "sharpe annual sortino ir omega ulcer mdd mar cvar95".split()


def rank(rows):
    result = []
    for col in HIGH + LOW:
        for m in MECHANISMS:
            entries = [x for x in rows if x["case"] == m]
            assert len(entries) == 3 and all(int(x["eligible"]) for x in entries)
            for x in entries:
                val = float(x[col])
                direction = 1 if col in HIGH else -1
                place = 1 + sum(
                    (float(y[col]) - val) * direction > 1e-10 for y in entries
                )
                result.append(
                    dict(
                        metric=col,
                        strategy=x["strategy"],
                        case=m,
                        preferred="high" if direction == 1 else "low",
                        value=val,
                        rank=place,
                    )
                )
    return result


def summarize(r, market):
    # r is [draw, day]. Include initial NAV in drawdown, exclude from the RMS count.
    a = r.mean(axis=1) * 252
    active = r - market
    level = np.cumprod(1 + r, axis=1)
    annual = level[:, -1] ** (252 / r.shape[1]) - 1
    dd = 1 - level / np.maximum(1, np.maximum.accumulate(level, axis=1))
    worst = dd.max(axis=1)
    n = (r.shape[1] + 19) // 20
    return np.stack(
        [
            a / (r.std(axis=1, ddof=1) * np.sqrt(252)),
            annual,
            a / np.sqrt(252 * np.mean(np.minimum(r, 0) ** 2, axis=1)),
            np.sqrt(252) * active.mean(axis=1) / active.std(axis=1, ddof=1),
            np.maximum(r, 0).sum(axis=1) / -np.minimum(r, 0).sum(axis=1),
            np.sqrt((dd * dd).mean(axis=1)),
            worst,
            annual / worst,
            -np.partition(r, n - 1, axis=1)[:, :n].mean(axis=1),
        ],
        axis=1,
    )


def interval(rows, bm, returns, block=60):
    rng = np.random.default_rng([SEED, len(bm), block])
    n = len(bm)
    starts = rng.integers(n, size=(DRAWS, (n + block - 1) // block))
    sims = np.empty((6, DRAWS, len(BOOT)))
    for start in range(0, DRAWS, 64):
        end = min(start + 64, DRAWS)
        ids = ((starts[start:end, :, None] + np.arange(block)) % n).reshape(
            end - start, -1
        )[:, :n]
        ref = bm[ids]
        for i, r in enumerate(returns):
            sims[i, start:end] = summarize(r[ids], ref)
    for i, r in enumerate(returns):
        np.testing.assert_allclose(
            summarize(r[None, :], bm)[0], [float(rows[i][c]) for c in BOOT], rtol=1e-10
        )
    for i, j in combinations(range(6), 2):
        x, y = rows[i], rows[j]
        if x["case"] != y["case"]:
            continue
        for h, col in enumerate(BOOT):
            delta = float(x[col]) - float(y[col])
            a, b = np.quantile(sims[i, :, h] - sims[j, :, h], [0.025, 0.975])
            yield dict(
                case=x["case"],
                left=x["strategy"],
                right=y["strategy"],
                metric=col,
                diff=delta,
                low=a,
                high=b,
                block=block,
            )


def contribution(root, rows):
    tape = read(ROOT / "062/trades.csv")
    trades = {}
    out = []
    tails = []
    for row in rows:
        k, m = row["strategy"], row["case"]
        closed = [
            x
            for x in tape
            if x["strategy"] == k and x["case"] == m and int(x["closed"])
        ]
        assert len(closed) == int(row["closed_trades"])
        net = sum(float(x["net"]) for x in closed)
        pos = sum(max(0, float(x["net"])) for x in closed)
        assert abs(net - float(row["closed_net"])) < 1e-5
        assert np.isclose(pos / (pos - net), float(row["pf"]))
        assert np.isclose(
            np.mean([float(x["net"]) / float(x["risk"]) for x in closed]),
            float(row["mean_r"]),
        )
        trades[k, m] = {(x["entry"], x["symbol"]): x for x in closed}
        assert len(trades[k, m]) == len(closed)
        big = [x for x in closed if float(x["r"]) >= 10]
        tails.append(
            dict(
                strategy=k,
                case=m,
                count=len(closed),
                large=len(big),
                fraction=len(big) / len(closed),
                net_share=sum(float(x["net"]) for x in big) / net,
            )
        )
    for m in MECHANISMS:
        keys = set.intersection(*(set(trades[k, m]) for k in KEYS))
        split = {j for j in keys if int(trades[KEYS[0], m][j]["sales"]) > 1}
        for name, part in (
            ("shared", keys),
            ("multi", split),
            ("single", keys - split),
        ):
            for k in KEYS:
                obs = [trades[k, m][j] for j in sorted(part)]
                out.append(
                    dict(
                        strategy=k,
                        case=m,
                        group=name,
                        count=len(part),
                        mean_r=np.mean([float(x["r"]) for x in obs]),
                        net=sum(float(x["net"]) for x in obs),
                    )
                )
    write(root / "common.csv", out)
    write(root / "right_tail.csv", tails)


def run(root, src):
    assert (
        __debug__
        and root.resolve().parent == ROOT.resolve()
        and src.resolve() == (ROOT / "062").resolve()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
        and seal(src)[0] == PIN062
    )
    shutil.copyfile(__file__, root / Path(__file__).name)
    days = json.loads((src / "days.json").read_bytes())
    market, pr = getbench(days)
    rows = read(src / "summary.csv")
    assert len(rows) == 6
    with np.load(src / "curves.npz") as z:
        paths = [
            np.r_[INITIAL, z[x["strategy"] + "__" + x["case"] + "__main"]] for x in rows
        ]
    returns = [np.diff(p) / p[:-1] for p in paths]
    write(root / "rank.csv", rank(rows))
    contribution(root, rows)
    intervals = list(interval(rows, market, returns))
    write(root / "paired.csv", intervals)
    print(
        "intervals excl 0",
        [
            (x["metric"], x["case"], x["left"], x["right"])
            for x in intervals
            if x["low"] * x["high"] > 0
        ],
    )
    assert len(intervals) == 54
    write_json(
        root / "version.json",
        dict(
            source=PIN062,
            script=digest(Path(__file__)),
            seed=SEED,
            block=60,
            draws=DRAWS,
            argv=sys.argv,
        ),
    )
    print("ok", len(rows), len(intervals))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
