"""Risk/amount/stop factorial, one-entry matched paths, and sensitivity diagnostics."""

from pathlib import Path
from collections import defaultdict
import sys
import json
from io import BytesIO
from zipfile import ZipFile
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.dual import frozen
from studies.cn_cross.experiments.shape import PIN
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.validation.front_compare import rows
from studies.cn_cross.validation import split_factors as sf
from studies.cn_cross.validation.metrics import (
    performance,
    rolling,
    SEED,
    DRAWS,
)
from studies.cn_cross.validation.pyramid_stats import resample, PERIODS
from studies.cn_cross.strategies.split import G, MODES, SINGLE, DIAG, EXTRA


def first(m):
    return "N" + m[1::2]


def groups():
    # US is kept separate from single first-matched controls and two-layer paths.
    candidates = [m for m, p in MODES.items() if m not in DIAG and len(p["caps"]) == 2]
    return dict(
        grid=list(G),
        grid20=[m for m in G if sum(G[m]["caps"]) <= 0.20 + 1.0e-12],
        layered=[m for m in candidates if MODES[m]["layered"] and m != "FLB"],
        two=[m for m in candidates if m != "FLB"],
        two20=[
            m
            for m in candidates
            if m != "FLB" and sum(MODES[m]["caps"]) <= 0.20 + 1e-12
        ],
        single=list(SINGLE) + ["US"],
        all=[m for m in MODES if m not in DIAG] + ["FS100"],
    )


def paired():
    for m in G:
        yield m, first(m)
        if m[-1] == "0":
            yield m, m[:-1] + "1"
        if m[-2] == "1":
            yield m, m[:-2] + "0" + m[-1]
    for family in "PHM":
        for stop in ("21", "22", "31", "32"):
            m = family + stop
            if family != "M":
                yield m, "U" + m
                if stop != "22":
                    yield "X" + m, family + "22"
                    yield m, "X" + m
                    yield "U" + m, "U" + family + "22"
            if stop != "22":
                yield m, family + "22"
    for m in list(G) + list(EXTRA) + list(SINGLE):
        for b in ["P22", "UH22", "US", "FS100"]:
            if m != b:
                yield m, b
    for m in DIAG:
        yield m, "FS100"


def summarize(k, m, path, days, tables, by, returns, stress=None):
    nav = np.r_[INITIAL, path]
    ret = np.diff(nav) / nav[:-1]
    returns[m] = ret
    p = MODES.get(m)
    charge = ret - 0.001 * stress / nav[:-1] if stress is not None else None
    if charge is not None:
        st = performance(np.r_[1.0, (1 + charge).cumprod()], charge)
        tables["cost"].append(dict(case=k, mode=m, **st))
    for period, i in PERIODS:
        segment = ret[i:]
        result = performance(nav[i:], segment)
        window = rolling(days[i:], segment)
        row = dict(
            case=k,
            mode=m,
            period=period,
            **result,
            windows=len(window),
            rate=sum(v > 1 for _, v in window) / len(window),
            budget=sum(p["caps"]) if p else 0.0,
            risk=sum(p["risks"]) if p else 0.01,
            eligible=int(
                (result["drawdown"] if not i else by[m, "all"]["drawdown"]) >= -0.3
            ),
            diagnostic=int(m in DIAG),
        )
        by[m, period] = row
        tables["metrics"].append(row)
    for year in range(2017, 2027):
        a = next(i for i, x in enumerate(days) if int(x[:4]) == year)
        b = next((i for i, x in enumerate(days) if int(x[:4]) == year + 1), len(days))
        tables["years"].append(dict(case=k, mode=m, year=year, ret=nav[b] / nav[a] - 1))


def contrasts(k, by, returns, tables, period, i):
    modes = list(returns)
    r = np.column_stack([returns[m][i:] for m in modes])
    draws = dict(zip(modes, resample(r, 60), strict=True))
    for a, b in dict.fromkeys(paired()):
        diff = draws[a] - draws[b]
        lo, hi = np.quantile(diff, [0.025, 0.975])
        delta = {
            name: by[a, period][name] - by[b, period][name]
            for name in ("annual", "sharpe", "drawdown", "rate")
        }
        tables["pairs"].append(
            dict(case=k, period=period, trial=a, base=b, **delta, low60=lo, high60=hi)
        )
    # Fixed first position, averaged over the 64 balanced cells.
    for idx, name in [
        (None, "全部"),
        (2, "加仓资金"),
        (4, "加仓风险"),
        (6, "加仓止损"),
    ]:
        for bit in ["0", "1"] if idx else ["-"]:
            ids = [m for m in G if not idx or m[idx] == bit]
            sample = np.mean([draws[m] - draws[first(m)] for m in ids], axis=0)
            lo, hi = np.quantile(sample, [0.025, 0.975])
            diffs = [
                by[m, period]["sharpe"] - by[first(m), period]["sharpe"] for m in ids
            ]
            tables["increment"].append(
                dict(
                    case=k,
                    period=period,
                    factor=name,
                    bit=bit,
                    n=len(ids),
                    positive=sum(x > 0 for x in diffs),
                    sharpe=np.mean(diffs),
                    low60=lo,
                    high60=hi,
                )
            )


def ranks(k, by, tables):
    for group, sequence in groups().items():
        ok = [m for m in sequence if by[m, "all"]["eligible"]]
        ok.sort(key=lambda m: -by[m, "all"]["sharpe"])
        for rank, m in enumerate(ok, 1):
            post = by[m, "post"]
            tables["ranking"].append(
                dict(
                    group=group,
                    rank=rank,
                    count=len(ok),
                    **by[m, "all"],
                    post=post["sharpe"],
                    post_dd=post["drawdown"],
                    post_annual=post["annual"],
                )
            )


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert json.loads((root / "design.json").read_bytes())["policies"] == MODES
    checks = read(root / "checks.csv")
    assert len(checks) == 600 and len(read(root / "controls.csv")) == 108
    assert all(int(x["actual_over"]) == 0 for x in checks if x["mode"] not in DIAG)
    days = json.loads((root / "inputs.json").read_bytes())["days"][120:]
    assert len(days) == 2417 and days[1216] == "2021-12-31"
    tables = defaultdict(list)
    pack = ROOT / "020/CSI300_front.zip"
    assert digest(pack) == PIN
    with ZipFile(pack) as z:
        baseline = {
            (r["case"], r["period"]): r
            for r in rows(z, "tables/metrics.csv")
            if r["mode"] == "FS100"
        }
    with frozen("016") as z:
        for k in "ABCDEF":
            by = {}
            returns = {}
            for m in MODES:
                with np.load(root / "daily" / f"{k}_{m}.npz") as a:
                    summarize(k, m, a["nav"], days, tables, by, returns, a["turnover"])
            with np.load(BytesIO(z.read(f"audit/FS100_{k}.npz"))) as a:
                summarize(k, "FS100", a["nav"], days, tables, by, returns)
            for p, _i in PERIODS:
                for f in ["sharpe", "annual", "drawdown"]:
                    assert abs(float(baseline[k, p][f]) - by["FS100", p][f]) < 1.0e-12
            with exclusive():
                sf.analyze(k, returns, tables, days)
                for p, i in PERIODS:
                    contrasts(k, by, returns, tables, p, i)
                ranks(k, by, tables)
            print(k, len(tables["metrics"]), len(tables["pairs"]), flush=True)
    assert len(tables["metrics"]) == 1212 and len(tables["factors"]) == 252
    dest = root / "tables"
    dest.mkdir()
    for name, data in tables.items():
        write(dest / (name + ".csv"), data)
    with (dest / "sampling.json").open("x") as f:
        json.dump(
            dict(
                draws=DRAWS,
                seed=SEED,
                block=60,
                groups=groups(),
                script=digest(Path(__file__)),
            ),
            f,
        )
    print({k: len(v) for k, v in tables.items()})


if __name__ == "__main__":
    run(Path(sys.argv[1]))
