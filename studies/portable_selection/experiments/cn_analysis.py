"""Paired diagnostics for fixed A-share assignments, without optimizing the ranks."""

import sys
import csv
import gzip
from pathlib import Path
from math import fsum
import numpy as np
from .common import read, load, seal, guard, write, dump
from .cn_ledger import ARMS, PIN11
from .cn_actions import PIN8
from .cn_inputs import GROUPS

PINS = {
    "008": PIN8,
    "011": PIN11,
    "010": "9311cb6522bd555b76dfc0f6f996d08f536612ba390a053013c4170e599e7532",
    "003": "65d5d22f4169ed2c75adcfef4f726b95a599d964980769a147e252218ada607d",
    "005": "5b6ada729a36b23e7beabe1026821c1595ed32b6d9f842495b995edaec1e5dfe",
    "012": "6d7bb6d844b65f6643233970f41d00eeb6dee87964d0882b87ef0891fd530381",
}
MODES = ("auction", "guard02")


def metrics(a):
    r = np.diff(a) / a[:-1]
    dev = np.std(r, ddof=1) * np.sqrt(252)
    dd = 1 - a / np.maximum.accumulate(a)
    j = int(dd.argmax())
    i = int(a[: j + 1].argmax())
    return dict(
        total=a[-1] / a[0] - 1,
        cagr=(a[-1] / a[0]) ** (252 / len(r)) - 1,
        sharpe=r.mean() * 252 / dev,
        mdd=dd[j],
        vol=dev,
        peak=i,
        valley=j,
    )


def resample(a, block, nrep=5000):
    """All portfolios are paired. The final block is truncated to the exact length."""
    r = np.diff(a, axis=0) / a[:-1]
    n, k = r.shape
    counts = np.full((n + block - 1) // block, block)
    counts[-1] = n - (len(counts) - 1) * block
    g = np.random.default_rng([20261221, block, n])
    idx = g.integers(0, n, (nrep, len(counts)))

    def sums(arr):
        cum = np.vstack([np.zeros(k), np.cumsum(np.vstack([arr, arr[:block]]), axis=0)])
        return (cum[idx + counts] - cum[idx]).sum(1)

    total = sums(r)
    s = total / n / np.sqrt((sums(r**2) - total**2 / n) / (n - 1)) * np.sqrt(252)
    annual = np.expm1(sums(np.log1p(r)) * (252 / n))
    direct = r[((idx[0, :, None] + np.arange(block)) % n).ravel()[:n]]
    np.testing.assert_allclose(
        s[0], np.sqrt(252) * direct.mean(0) / direct.std(0, ddof=1), atol=1e-10
    )
    np.testing.assert_allclose(
        annual[0], np.prod(1 + direct, axis=0) ** (252 / n) - 1, atol=1e-10
    )
    return s, annual


def bootstrap(nav):
    rows = []
    tags = [f"base__{g}__{m}" for m in MODES for g in ARMS]
    series = np.stack([nav[k] for k in tags], 1)
    for block in [60, 20, 120]:
        s, a = resample(series, block)
        for j, tag in enumerate(tags):
            _, g, m = tag.split("__")
            if g == "CSI":
                continue
            b = tags.index(f"base__CSI__{m}")
            row = dict(arm=g, case=m, block=block)
            for metric, x in [("sharpe", s), ("cagr", a)]:
                diff = x[:, j] - x[:, b]
                lo, hi = np.quantile(diff, [0.025, 0.975])
                row[metric] = metrics(nav[tag])[metric] - metrics(nav[tags[b]])[metric]
                row[metric + "_lo"] = lo
                row[metric + "_hi"] = hi
            rows.append(row)
    return rows


def analyze(root, storage):
    guard(root)
    for i, t in PINS.items():
        assert seal(storage / i) == t, i
    src = storage / "012"
    days = load(src / "meta.json")["days"]
    assert days[0] == "2017-01-03" and days[-1] == "2026-09-24"
    rows = read(src / "accounts.csv")
    with np.load(src / "nav.npz") as z:
        nav = dict(z)
    with np.load(storage / "010/nav.npz") as z:
        prior = dict(z)
    positions = read(src / "trades.csv")
    checks = read(src / "entitlements.csv")
    write(root / "flagged.csv", [x for x in checks if "True" in (x["watch"], x["gap"])])
    assert len(rows) == len(nav) == len(prior) == 28 and not load(src / "claims.json")
    assert not any(int(x["gaps"]) for x in rows)
    weeklies = read(storage / "008/choices.csv")
    dates = ["initial"] + days
    summary, periods, attrib = [], [], []
    for row in rows:
        arm, mode, scenario = row["arm"], row["case"], row["scenario"]
        tag = f"{scenario}__{arm}__{mode}"
        a = nav[tag]
        assert len(a) == len(dates) and a[0] == 1e7 and np.all(a > 0)
        with gzip.open(src / (tag + "_daily.csv.gz"), "rt", encoding="utf-8-sig") as f:
            for i, t in enumerate(csv.DictReader(f), 1):
                assert dates[i] == t["day"] and float(t["nav"]) == a[i]
                assert (
                    abs(
                        float(t["cash"])
                        + float(t["mv"])
                        + float(t["receivable"])
                        - a[i]
                    )
                    < 1e-5
                )
            assert i == len(days)
        trades = [t for t in positions if t["tag"] == tag]
        assert abs(fsum(float(t["net"]) for t in trades) - a[-1] + 1e7) < 1e-5
        if arm in ("CSI", "outside", "exliq"):
            assert all(int(t["member"]) == (arm == "CSI") for t in trades)
        x = metrics(a)
        y = metrics(prior[tag])
        closed = [float(t["net"]) for t in trades if t["exit"]]
        sumfees = fsum(
            float(row[k]) for k in ("stamp", "slippage", "transfer", "commission")
        )
        summary.append(
            dict(
                **row,
                **{k: x[k] for k in ["cagr", "sharpe", "mdd", "vol", "total"]},
                start=dates[x["peak"]],
                trough=dates[x["valley"]],
                end=a[-1],
                cumfees=sumfees,
                win=sum(c > 0 for c in closed) / len(closed),
                netprofit=a[-1] - 1e7,
                prior_cagr=y["cagr"],
                prior_sharpe=y["sharpe"],
                prior_mdd=y["mdd"],
            )
        )
        if scenario != "base":
            continue
        if arm == "CSI":
            assert np.array_equal(prior[tag], a)
        if arm == "all":
            for member in [1, 0]:
                subset = [t for t in trades if int(t["member"]) == member]
                cash = fsum(float(t["net"]) for t in subset)
                cost = fsum(float(t["amount"]) * float(t["capital"]) for t in subset)
                attrib.append(
                    dict(
                        arm=arm,
                        case=mode,
                        member=member,
                        count=len(subset),
                        share=len(subset) / len(trades),
                        names=len(set(t["symbol"] for t in subset)),
                        open=sum(not t["exit"] for t in subset),
                        profit=cash,
                        profit_10k=cash / 1e4,
                        cost=cost,
                        rate=cash / cost,
                    )
                )
        for key in ["early", "late", "recent"] + sorted({d[:4] for d in days}):
            first, last = {
                "early": ("2017", "2021"),
                "late": ("2022", "2026"),
                "recent": ("2025", "2026"),
            }.get(key, (key, key))
            idx = [i for i, d in enumerate(days) if first <= d[:4] <= last]
            t = metrics(a[idx[0] : idx[-1] + 2])
            periods.append(
                dict(
                    arm=arm,
                    case=mode,
                    period=key,
                    begin=days[idx[0]],
                    end=days[idx[-1]],
                    **{k: t[k] for k in ("total", "cagr", "sharpe", "mdd", "vol")},
                )
            )
    for r in summary:
        r["passpair"] = int(
            max(
                t["mdd"]
                for t in summary
                if (t["arm"], t["scenario"]) == (r["arm"], r["scenario"])
            )
            <= 0.3
        )
        if r["scenario"] == "base":
            print(
                r["arm"],
                r["case"],
                *[round(r[k], 5) for k in ["cagr", "sharpe", "mdd", "vol", "win"]],
                round(float(r["avg_weight"]), 3),
                r["gaps"],
                r["watch"],
            )
    poolstats = {
        r["universe"]: r
        for r in read(storage / "005/attribution.csv")
        if r["universe"] in GROUPS
    }
    score = []
    for r in read(storage / "003/summary.csv"):
        g = r["universe"]
        if g in GROUPS and r["period"] == "full":
            vals = [x for x in weeklies if x["universe"] == g]
            assert len(vals) == 498
            score.append(
                dict(
                    **r,
                    arm=g,
                    case=r["execution"],
                    members=poolstats[g]["in_index"],
                    eligible=poolstats[g]["pool_in_index"],
                    width=np.mean([int(v["size"]) for v in vals]),
                    same=np.mean([int(v["original_overlap"]) for v in vals]),
                )
            )
    write(root / "scores.csv", score)
    write(root / "summary.csv", summary)
    write(root / "periods.csv", periods)
    write(root / "attribution.csv", attrib)
    write(root / "paired.csv", bootstrap(nav))
    write(
        root / "daily.csv",
        [
            dict(
                date=d,
                **{k: v[i] / v[0] for k, v in nav.items() if k.startswith("base__")},
            )
            for i, d in enumerate(days, 1)
        ],
    )
    dump(root / "inputs.json", PINS)


if __name__ == "__main__":
    analyze(*map(Path, sys.argv[1:]))
