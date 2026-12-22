"""Validate official benchmarks and triage only archived paths, without trading."""

import json
import shutil
import sys
from pathlib import Path
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.strategies.pursuit import PLANS
from studies.cn_cross.experiments.pursuit_near import PROBE
from .paired import ROOT, KEYS
from vnpy_research.reporting import write_json

PIN037 = "ae1e03f4d0ad77d39efe365c2687924e8502833c2b3b71fab401b64a42817abd"
PINS = {
    "H00300": "f7e9cc49d382d904fa48c7b0c8f70da5fc8afebf418e858b4737d9b93d9b3ac1",
    "000300": "619b5b15bb823dd5d5ad3ca0df52fd878359bc4c34aca381acb309fb789e41d8",
}


def benchmarks(src, days):
    found = {}
    for sym, pin in PINS.items():
        data = src / (sym + ".bin")
        assert digest(data) == pin
        raw = json.loads(data.read_bytes())
        assert raw["success"] and raw["code"] == "200"
        rows = raw["data"]
        if sym == "H00300":
            # The issuer records an extra zero-volume observation outside A-share sessions.
            extra = [t for t in rows if t["tradeDate"] == "20180618"]
            assert (
                len(extra) == 1
                and extra[0]["tradingVol"] == 0
                and "2018-06-18" not in days
            )
            print("non-session omitted before differencing", extra)
            rows = [t for t in rows if t["tradeDate"] != "20180618"]
        dates = [t["tradeDate"] for t in rows]
        expect = ["20161230"] + [d.replace("-", "") for d in days]
        assert dates == expect, (
            sym,
            len(rows),
            set(expect) - set(dates),
            set(dates) - set(expect),
        )
        assert all(t["indexCode"] == sym and t["close"] > 0 for t in rows)
        level = np.array([t["close"] for t in rows])
        found[sym] = np.diff(level) / level[:-1]
        print(
            sym,
            len(rows),
            level[0],
            level[-1],
            (level[-1] / level[0]) ** (252 / len(days)) - 1,
        )
    return found


def route(k):
    if k[:3].isdigit():
        cycle, book, params = k.split("_", 2)
        if cycle in ("030", "031"):
            return "layers" if book == "P20" else "single"
        if len(book) > 1 or book not in "BDF" or "_" in params:
            return "mixed"
        table = PLANS if cycle == "027" else PROBE
        if params not in table:
            return "mixed"
        p = table[params]
        if len(p["caps"]) > 1:
            return "layers"
        if not p["trail"]:
            return "low_exit"
        if p["legacy"]:
            return "legacy"
        return "single"
    return "layers" if k.startswith("18") else "single"


def calculate(r, b):
    nav = np.r_[1.0, np.cumprod(1 + r)]
    dd = 1 - nav / np.maximum.accumulate(nav)
    down = np.sqrt((np.minimum(0, r) ** 2).mean() * 252)
    num = r.mean() * 252
    active = r - b
    n = int(np.ceil(0.05 * len(r)))
    cagr = nav[-1] ** (252 / len(r)) - 1
    return dict(
        annual=cagr,
        sharpe=num / (np.std(r, ddof=1) * np.sqrt(252)),
        drawdown=-max(dd),
        sortino=num / down,
        mar=cagr / max(dd),
        ulcer=np.sqrt((dd[1:] ** 2).mean()),
        cvar95=-np.partition(r, n)[:n].mean(),
        ir=np.sqrt(252) * np.mean(active) / np.std(active, ddof=1),
    )


def screen(root, prior, src):
    assert root.resolve().parent == ROOT.resolve() and __debug__
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert seal(prior)[0] == PIN037
    for name in ("metric_plan.md", "metric_screen.py"):
        shutil.copyfile(Path(__file__).parent / name, root / name)
    days = json.loads((prior / "calendar.json").read_bytes())
    assert len(days) == 2417
    bm = benchmarks(src, days)
    write(
        root / "benchmark.csv",
        [
            dict(day=d, total=t, price=p)
            for d, t, p in zip(days, bm["H00300"], bm["000300"], strict=True)
        ],
    )
    history = read(prior / "universe.csv")
    cut = min(float(x["sharpe"]) for x in history if x["strategy"] in KEYS)
    output = []
    with np.load(prior / "returns.npz") as returns:
        for row in history:
            k = row["strategy"]
            stats = calculate(returns[row["representative"]], bm["H00300"])
            for t in ("annual", "sharpe", "drawdown"):
                assert abs(stats[t] - float(row[t])) < 1e-9
            output.append(
                dict(
                    **row,
                    route=route(k),
                    eligible=int(stats["drawdown"] >= -0.3),
                    lower=int(stats["sharpe"] < cut - 1e-10),
                    **{t: value for t, value in stats.items() if t not in row},
                )
            )
    assert len(output) == 639 and sum(int(x["unique"]) for x in output) == 537
    write(root / "history.csv", output)
    print("threshold", cut)
    by_name = {x["strategy"]: x for x in output}
    for group in ("all", "single", "layers", "mixed", "legacy", "low_exit"):
        paths = [x for x in output if group == "all" or x["route"] == group]
        qualified = [x for x in paths if x["eligible"] and x["lower"]]
        print(group, len(paths), len(qualified), len({x["sha"] for x in qualified}))
        if qualified:
            print(
                [
                    (
                        k,
                        round(
                            float(
                                (y := max(qualified, key=lambda x: float(x[k]) * sign))[
                                    k
                                ]
                            ),
                            4,
                        ),
                        y["strategy"],
                    )
                    for k, sign in zip(
                        ("annual", "sortino", "mar", "ulcer", "cvar95", "ir"),
                        (1, 1, 1, -1, -1, 1),
                        strict=True,
                    )
                ]
            )
    write_json(
        root / "input.json",
        dict(
            origin=PIN037,
            benchmarks=PINS,
            cut=cut,
            argv=sys.argv,
            code=digest(Path(__file__)),
            baseline=[by_name[k] for k in KEYS],
        ),
    )


if __name__ == "__main__":
    screen(*map(Path, sys.argv[1:]))
