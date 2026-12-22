"""How many observable trades and how much Sharpe dispersion for a fixed paper period?"""

import csv
import io
import lzma
import sys
import json
import shutil
from pathlib import Path
from zipfile import ZipFile
from bisect import bisect_left
from hashlib import sha256
from collections import defaultdict
from statistics import median
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.experiments.replay import ROOT

PIN = "fb7f3a75c61ce56aee284c192877127a984077ca4835f8c30dc55a539d0180e4"
KEYS = ["30A-26-VH", "22N-25-FR", "24A-25-FR"]
HORIZONS = [3, 6, 12, 18, 24, 36]


def month(d):
    return int(d[:4]) * 12 + int(d[5:7]) - 1


def boundary(index):
    y, m = divmod(index, 12)
    return f"{y:04d}-{m + 1:02d}-01"


def analyze(root, source):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert digest(source) == PIN
    with ZipFile(source) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            h, n = line.split("  ", 1)
            assert sha256(z.read(n)).hexdigest() == h
        days = json.loads(z.read("038/days.json"))
        assert (
            days == sorted(set(days)) and len(days) == 2417 and days[-1] == "2026-12-16"
        )
        ix = {v: i for i, v in enumerate(days)}
        orders = defaultdict(list)
        for x in csv.DictReader(
            io.StringIO(lzma.decompress(z.read("038/reset_orders.csv.xz")).decode())
        ):
            if x["strategy"] in KEYS:
                orders[(int(x["scenario"][4:]), x["strategy"])].append(x)
        with np.load(io.BytesIO(z.read("038/reset_nav.npz"))) as nv:
            navs = {(y, k): nv[f"{y}_{k}"] for y, k in orders}
        with np.load(io.BytesIO(z.read("037/returns.npz"))) as hist:
            for key in KEYS:
                nav = np.r_[1e7, navs[(2017, key)]]
                assert np.allclose(
                    np.diff(nav) / nav[:-1], hist[key], atol=1e-13, rtol=0
                )
    assert len(orders[2017, KEYS[0]]) == 824
    windows = []
    summary = []
    holding = []
    for k in KEYS:
        exits = [x for x in orders[2017, k] if x["reason"] in ("stop", "trail")]
        assert all(x["layer"] == "1" and x["side"] == "SELL" for x in exits)
        assert len(exits) == len(set((x["entry"], x["symbol"]) for x in exits))
        durations = [ix[x["day"]] - ix[x["entry"]] for x in exits]
        holding.append(
            dict(
                key=k,
                entries=sum(x["side"] == "BUY" for x in orders[2017, k]),
                stop_trail=len(exits),
                median_days=median(durations),
                p90_days=np.quantile(durations, 0.9),
            )
        )
    for mode in ["rolling", "cash_january"]:
        for n in HORIZONS:
            batch = defaultdict(list)
            for t in range(month(days[0]), month(days[-1]) - n + 1):
                start = t // 12 if mode == "cash_january" else 2017
                if mode == "cash_january" and (
                    t % 12 != 0 or (start, KEYS[0]) not in orders
                ):
                    continue
                a = bisect_left(days, boundary(t))
                b = bisect_left(days, boundary(t + n))
                assert a < b < len(days) and days[b - 1][:7] == boundary(t + n - 1)[:7]
                current = {}
                for k in KEYS:
                    nav = np.r_[1e7, navs[start, k]][a : b + 1]
                    if mode == "cash_january":
                        assert nav[0] == nav[1] == 1e7
                    ret = nav[1:] / nav[:-1] - 1
                    assert np.isfinite(ret).all() and ret.std() > 0
                    fills = [x for x in orders[start, k] if a <= ix[x["day"]] < b]
                    buys = [x for x in fills if x["side"] == "BUY"]
                    completed = [
                        x
                        for x in fills
                        if x["reason"] in ("stop", "trail") and ix[x["entry"]] >= a
                    ]
                    assert len(completed) <= len(buys)
                    current[k] = dict(
                        mode=mode,
                        months=n,
                        strategy=k,
                        start=days[a],
                        end=days[b - 1],
                        sessions=len(ret),
                        entries=len(buys),
                        entry_days=len(set(x["day"] for x in buys)),
                        stop_trail_rounds=len(completed),
                        fills=len(fills),
                        net=nav[-1] / nav[0] - 1,
                        sharpe=np.sqrt(252) * ret.mean() / ret.std(ddof=1),
                        drawdown=(nav / np.maximum.accumulate(nav) - 1).min(),
                    )
                for k, x in current.items():
                    x["spread"] = x["sharpe"] - current[KEYS[1]]["sharpe"]
                    windows.append(x)
                    batch[k].append(x)
            for k, rows in batch.items():

                def vec(f, rows=rows):
                    return np.array([x[f] for x in rows])

                rec = dict(
                    mode=mode,
                    months=n,
                    strategy=k,
                    windows=len(rows),
                    losses=int((vec("net") < 0).sum()),
                    beats_base=int((vec("spread") > 0).sum()),
                )
                for f in [
                    "entries",
                    "entry_days",
                    "stop_trail_rounds",
                    "fills",
                    "sharpe",
                    "spread",
                    "net",
                ]:
                    for p in [10, 50, 90]:
                        rec[f + "_" + str(p)] = np.percentile(vec(f), p)
                summary.append(rec)
                if k == KEYS[0]:
                    print(
                        mode,
                        n,
                        len(rows),
                        "losses",
                        rec["losses"],
                        "wins",
                        rec["beats_base"],
                        "buys days closes S gap",
                        *[
                            round(rec[f + "_" + str(p)], 3)
                            for f in [
                                "entries",
                                "entry_days",
                                "stop_trail_rounds",
                                "sharpe",
                                "spread",
                            ]
                            for p in [10, 50, 90]
                        ],
                    )
    assert len(summary) == 36
    for x in holding:
        print(x)
    write(root / "horizon.csv", summary)
    write(root / "windows.csv", windows)
    write(root / "holding.csv", holding)
    dst = root / "paper_horizon.py"
    assert not dst.exists()
    shutil.copyfile(__file__, dst)
    with (root / "inputs.json").open("x") as f:
        json.dump(
            dict(
                source=str(source),
                sha256=PIN,
                code=digest(dst),
                argv=sys.argv,
                python=sys.version,
                numpy=np.__version__,
                strategies=KEYS,
                months=HORIZONS,
            ),
            f,
            indent=2,
        )


if __name__ == "__main__":
    analyze(*map(Path, sys.argv[1:]))
