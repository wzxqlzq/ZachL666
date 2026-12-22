"""Segment metrics, fixed-risk factorial contrasts and ranking by Sharpe subject to 30% drawdown."""

from pathlib import Path
import gzip
import csv
import sys
import json
from io import BytesIO
from collections import defaultdict
from math import ceil, fsum
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.dual import frozen
from studies.cn_cross.experiments.front import old
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.strategies.front import MODES, PRIMARY
from studies.cn_cross.validation.pyramid_stats import resample, PERIODS
from studies.cn_cross.validation.metrics import (
    performance,
    rolling,
    BLOCKS,
    DRAWS,
    SEED,
)

LEGACY = ["FS100", "FP100", "limit050"]


def get(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def record(tables, matrices, by, k, m, d, days):
    nav = np.r_[INITIAL, d["nav"]]
    rr = np.diff(nav) / nav[:-1]
    matrices[k, m] = rr
    for p, i in PERIODS:
        a = {f: x[i:] for f, x in d.items()}
        hold = a["names"] > 0
        windows = rolling(days[i:], rr[i:])
        hits = sum(v > 1 for _, v in windows)
        for day, s in windows:
            tables["windows"].append(dict(case=k, mode=m, period=p, day=day, sharpe=s))
        r = dict(
            case=k,
            mode=m,
            period=p,
            **performance(nav[i:], rr[i:]),
            usage=a["gross"].mean(),
            names=a["names"].mean(),
            effective=a["effective"][hold].mean(),
            weight=a["weight"][hold].mean(),
            weight3=a["weight3"][hold].mean(),
            largest=max(a["largest"]),
            hits=hits,
            windows=len(windows),
            rate=hits / len(windows),
        )
        by[k, m, p] = r
        tables["metrics"].append(r)
    for year in range(2017, 2027):
        ix = [j for j, v in enumerate(days) if v.startswith(str(year))]
        tables["years"].append(
            dict(case=k, mode=m, year=year, ret=nav[ix[-1] + 1] / nav[ix[0]] - 1)
        )


def summarize_trades(folder, m, k, c, tables):
    fills = get(folder / "fills.csv.gz")
    trade = get(folder / "trades.csv.gz")
    buys = [x for x in fills if x["side"] == "BUY"]
    initial = [x for x in buys if x["layer"] == "1"]
    extra = [x for x in buys if x["layer"] != "1"]
    assert len(initial) == len(trade) and len(buys) == int(c["buys"])
    closed = sorted(float(t["ret"]) for t in trade if t["exit"])
    n = ceil(0.05 * len(closed))

    def average(items):
        return fsum(items) / len(initial)

    r = dict(
        case=k,
        mode=m,
        entries=len(initial),
        fills=len(extra),
        partial=int(c["partials"]),
        firstvalue=average(
            float(x["qty"]) * float(x["price"]) / float(x["capital"]) for x in initial
        ),
        firstrisk=average(
            float(x["qty"]) * 2 * float(x["atr"]) / float(x["capital"]) for x in initial
        ),
        amount=average(float(x["amount"]) for x in trade),
        risk=average(float(x["nominal"]) for x in trade),
        first_rbind=average(x["reason"] == "risk" for x in initial),
        first_reduced=average(int(x["qty"]) < int(x["requested"]) for x in initial),
        with_add=average(int(x["layers"]) > 1 for x in trade),
        legs=average(float(x["layers"]) for x in trade),
        reduced=average(int(x["reduced"]) for x in trade),
        fees=fsum(float(x["fee"]) for x in fills),
        first_pnl=fsum(float(t["first"]) for t in trade),
        add_pnl=fsum(float(t["adds"]) for t in trade),
        worst=closed[0],
        tail=fsum(closed[:n]) / n,
    )
    tables["trades"].append(r)
    return r


def comparisons():
    for shape in "ETHKB":
        for prefix in ("", "Q", "F"):
            if prefix and shape == "T":
                continue
            a = prefix + "L" + shape
            for b in (
                prefix + "U" + shape,
                prefix + "LE",
                prefix + "UE",
                "US",
                "FS100",
                "limit050",
                "FLE",
            ):
                if a != b:
                    yield a, b
        if shape != "E":
            yield "U" + shape, "UE"
            yield "U" + shape, "US"
        if shape != "T":
            yield "QL" + shape, "FL" + shape
            if shape != "E":
                yield "QL" + shape, "L" + shape
                yield "FL" + shape, "L" + shape
    yield "US", "FS100"
    yield "UE", "US"


def analyze(by, matrices, tables, pools):
    pairs = list(dict.fromkeys(comparisons()))
    modes = MODES + LEGACY
    for k in pools:
        for period, i in PERIODS:
            r = np.stack([matrices[k, m][i:] for m in modes], axis=1)
            with exclusive():
                samples = {b: resample(r, b) for b in BLOCKS}

            def contrast(a, b, c=None, d=None, *, k=k, period=period, samples=samples):
                terms = (
                    [(1, a), (-1, b)]
                    if c is None
                    else [(1, a), (-1, b), (-1, c), (1, d)]
                )

                def diff(f):
                    return sum(w * by[k, m, period][f] for w, m in terms)

                row = dict(
                    case=k,
                    period=period,
                    trial=a,
                    base=b,
                    **{
                        f: diff(f)
                        for f in "annual sharpe drawdown effective usage rate".split()
                    },
                )
                for block, values in samples.items():
                    z = sum(w * values[modes.index(m)] for w, m in terms)
                    row["low" + str(block)], row["high" + str(block)] = np.quantile(
                        z, [0.025, 0.975]
                    )
                return row

            for a, b in pairs:
                tables["effects"].append(contrast(a, b))
            for shape in "THKB":
                tables["interaction"].append(
                    contrast("L" + shape, "U" + shape, "LE", "UE")
                )
        print(k, len(tables["effects"]), flush=True)
    for k in pools:
        for universe, group in [
            ("primary", PRIMARY),
            ("sensitivity", [m for m in MODES if m not in PRIMARY]),
            ("new", MODES),
            ("all", modes),
        ]:
            qualified = [m for m in group if by[k, m, "all"]["drawdown"] >= -0.30]
            ranked = sorted(qualified, key=lambda m: -by[k, m, "all"]["sharpe"])
            for j, m in enumerate(ranked):
                full, post = [by[k, m, p] for p, i in PERIODS]
                tables["ranking"].append(
                    dict(
                        universe=universe,
                        rank=j + 1,
                        count=len(ranked),
                        **full,
                        recent=post["sharpe"],
                        recent_dd=post["drawdown"],
                        recent_annual=post["annual"],
                    )
                )
    return pairs


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    spec = json.loads((root / "design.json").read_bytes())
    checks = read(root / "checks.csv")
    assert len(checks) == 162 and len(read(root / "controls.csv")) == 120
    days = json.loads((root / "inputs.json").read_bytes())["days"][120:]
    assert len(days) == 2417 and days[1216] == "2021-12-31"
    tables = defaultdict(list)
    matrices = {}
    by = {}
    dest = root / "tables"
    dest.mkdir()
    fields = "nav names gross effective weight weight3 largest".split()
    for c in checks:
        k, m = c["case"], c["mode"]
        folder = root / "accounts" / m / k
        daily = get(folder / "daily.csv.gz")
        assert [x["day"] for x in daily] == days
        values = {f: np.array([float(x[f]) for x in daily]) for f in fields}
        record(tables, matrices, by, k, m, values, days)
        totals = summarize_trades(folder, m, k, c, tables)
        totals["reject_rate"] = sum(int(x["rejected"]) for x in daily) / sum(
            int(x["offered"]) for x in daily
        )
        assert (
            abs(totals["first_pnl"] + totals["add_pnl"] - values["nav"][-1] + INITIAL)
            < 1e-5
        )
    with frozen("016") as z, old() as zz:
        for m in LEGACY:
            archive = zz if m == "limit050" else z
            for k in spec["pools"]:
                with np.load(BytesIO(archive.read(f"audit/{m}_{k}.npz"))) as a:
                    values = {f: a[f if f != "largest" else "top1"] for f in fields}
                record(tables, matrices, by, k, m, values, days)
    for x in tables["metrics"]:
        x["eligible"] = int(by[x["case"], x["mode"], "all"]["drawdown"] >= -0.3)
    print(
        "eligible",
        sum(
            x["eligible"]
            for x in tables["metrics"]
            if x["period"] == "all" and x["mode"] in MODES
        ),
        flush=True,
    )
    pairs = analyze(by, matrices, tables, spec["pools"])
    with (dest / "sampling.json").open("x") as f:
        json.dump(
            dict(
                pairs=pairs,
                blocks=BLOCKS,
                draws=DRAWS,
                seed=SEED,
                script=digest(Path(__file__)),
            ),
            f,
        )
    for key, rows in tables.items():
        write(dest / (key + ".csv"), rows)
        print(key, len(rows))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
