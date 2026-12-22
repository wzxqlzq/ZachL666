"""Independent verification of aligned equity streams, conditional ranks and paired counts."""

import csv
import gzip
import json
import sys
import shutil
from pathlib import Path
from itertools import groupby
from hashlib import sha256
from math import sqrt
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.pursuit_check import seal
from .paired import ROOT, MECHANISMS, validate_pairs, write_json
from .pool_replay import PIN, KEY
from .multi import getbench

RUN_PIN = "0f1acf766025d91df6e857e9939164cb9cdc475c2970a7c2c53a7b90829f51af"
STOPPED = "579de5098094e6751ce212cd739c9590e31c1536feb7e2407b1cbd08b2734391"
GROUPS = ("weekly", "matched")
CORE = "annual sharpe mdd sortino mar ulcer cvar95 vol ir roll_median roll_positive mean_exposure mean_count mean_effective buys cancelled signals cancel_rate names closed_trades win_rate pf up_limit above_bid no_size 2022_sharpe 2025_sharpe".split()


def distribution(x):
    v = np.asarray(x, dtype=float)
    assert np.all(np.isfinite(v)) and len(v) == 100
    return dict(
        zip(
            ("min", "p10", "p25", "median", "p75", "p90", "max"),
            np.quantile(v, [0, 0.10, 0.25, 0.50, 0.75, 0.90, 1]),
            strict=True,
        )
    )


def scan(series, idx):
    a = series[:, idx[0] : idx[-1] + 2]
    r = a[:, 1:] / a[:, :-1] - 1
    assert np.all(np.diff(idx) == 1) and np.isfinite(r).all()
    total = a[:, -1] / a[:, 0] - 1
    sharpe = r.mean(axis=1) * sqrt(252) / r.std(axis=1, ddof=1)
    annual = np.expm1(np.log1p(total) * 252 / len(idx))
    mdd = 1 - (a / np.maximum.accumulate(a, axis=1)).min(axis=1)
    return dict(total=total, annual=annual, sharpe=sharpe, mdd=mdd)


def paired(first, second, ref1, ref2):
    ok = (first["mdd"] <= 0.30 + 1e-12) & (second["mdd"] <= 0.30 + 1e-12)
    high = (first["sharpe"] >= ref1["sharpe"]) & (second["sharpe"] >= ref2["sharpe"])
    beat = (first["annual"] >= ref1["annual"]) & (second["annual"] >= ref2["annual"])
    return dict(
        both=int(ok.sum()),
        both_high=int(high.sum()),
        both_annual=int(beat.sum()),
        both_risk_high=int((ok & high).sum()),
        both_positive=int(((first["annual"] > 0) & (second["annual"] > 0)).sum()),
        both_one=int(((first["sharpe"] >= 1) & (second["sharpe"] >= 1) & ok).sum()),
    )


def col(rows, key):
    return np.array([float(x[key]) for x in rows])


def inspect(tapes, rows):
    traded = {g: set() for g in (*GROUPS, "original")}
    applied = {g: set() for g in traded}
    for r in rows:
        name = r["variant"] + "__" + r["case"]
        with gzip.open(tapes / (name + ".csv.gz"), "rt", encoding="utf-8-sig") as f:
            n = k = b = 0
            for x in csv.DictReader(f):
                n += 1
                if not int(x["qty"]):
                    continue
                k += 1
                assert float(x["open"]) == float(x["price"]) and x["signal"] < x["day"]
                if x["side"] == "BUY":
                    b += 1
                    assert float(x["open"]) < float(x["upper"]) and float(
                        x["open"]
                    ) <= float(x["limit"])
                    traded[r["group"]].add(x["symbol"])
                else:
                    assert float(x["open"]) > float(x["lower"])
        assert [n, k, b] == [int(r[c]) for c in ["attempts", "fills", "buys"]]
    return traded, applied


def check_schedules(src, ranking):
    expected = {}
    with (src / "schedules.csv").open() as f:
        for (g, t), items in groupby(
            csv.DictReader(f), key=lambda z: (z["group"], z["trial"])
        ):
            if g == "weekly":
                expected[t] = {x["effective"]: x["symbols"] for x in items}
    with ranking.open(encoding="utf-8-sig") as f:
        n = 0
        for r in csv.DictReader(f):
            symbols = ",".join(sorted(r["ranking"].split(",")[:10]))
            assert expected[r["trial"]].pop(r["effective"]) == symbols
            n += 1
        assert n == 51000 and all(not v for v in expected.values())


def main(root, src, run, rank):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert seal(src)[0] == PIN and seal(run)[0] == RUN_PIN
    assert seal(ROOT / "069")[0] == STOPPED
    prior = list((ROOT / "069/orders").glob("*.csv.gz"))
    for path in prior:
        with gzip.open(path) as left, gzip.open(run / "orders" / path.name) as right:
            assert left.read() == right.read(), path.name
    print("identical order tapes from interrupted run", len(prior))
    assert digest(rank) == json.loads((src / "design.json").read_bytes())["ranking"]
    check_schedules(src, rank)
    shutil.copyfile(Path(__file__), root / "pool_compare.py")
    days = json.loads((run / "experiment.json").read_bytes())["days"]
    assert len(set(days)) == len(days) == 2417 and days == sorted(days)
    benchmark, _ = getbench(days)
    ref = INITIAL * np.r_[1, np.cumprod(1 + benchmark)]
    records = read(run / "accounts.csv")
    assert validate_pairs(records, (KEY,)) == {"original_000"} | {
        f"{g}_{i:03}" for g in GROUPS for i in range(1, 101)
    }
    meta = {(x["group"], x["trial"]): x for x in read(src / "pools.csv")}
    index = {}
    with np.load(run / "nav.npz") as z:
        assert len(z.files) == 402
        paths = {k: z[k] for k in z.files}
    assert len({sha256(a.tobytes()).digest() for a in paths.values()}) == 402
    for r in records:
        r.update(meta[r["group"], r["trial"]])
        r["cancel_rate"] = int(r["cancelled"]) / int(r["signals"])
        index[r["group"], int(r["trial"]), r["case"]] = r
    traded, applied = inspect(run / "orders", records)
    with (src / "schedules.csv").open() as f:
        for x in csv.DictReader(f):
            applied[x["group"]].update(x["symbols"].split(","))
    for g in applied:
        assert traded[g] <= applied[g]
    write(root / "accounts.csv", records)
    coverage = [
        dict(
            group=g,
            applied=len(applied[g]),
            traded=len(traded[g]),
            extra=len(traded[g] - traded["original"]),
        )
        for g in applied
    ]
    write(root / "coverage.csv", coverage)
    print(coverage)
    bounds = {
        "full": ("2017", "2026"),
        "early": ("2017", "2021"),
        "late": ("2022", "2026"),
        "recent": ("2025", "2026"),
        **{str(y): (str(y), str(y)) for y in range(2017, 2027)},
    }
    spans = {
        label: np.array([i for i, d in enumerate(days) if start <= d[:4] <= end])
        for label, (start, end) in bounds.items()
    }
    check = []
    per = []
    details = []
    risk = []
    delta = []
    series = {}

    for m in MECHANISMS:
        for g in GROUPS:
            batch = [index["original", 0, m], *[index[g, i, m] for i in range(1, 101)]]
            levels = np.stack([paths[q["variant"] + "__" + m] for q in batch])
            assert (
                levels.shape == (101, 2418)
                and (levels[:, 0] == INITIAL).all()
                and (levels > 0).all()
            )
            stats = {c: col(batch, c) for c in CORE}
            for key, value in scan(levels, spans["full"]).items():
                assert np.allclose(col(batch, key), value, atol=1e-11, rtol=0), key
            assert np.array_equal(stats["mdd"] <= 0.30 + 1e-12, col(batch, "eligible"))
            assert np.allclose(
                col(batch, "avg_weight"), stats["mean_exposure"], atol=1e-12, rtol=0
            )
            series[g, m] = stats
            for c, s in stats.items():
                less, eq, more = [
                    int(np.count_nonzero(condition))
                    for condition in (s[1:] < s[0], s[1:] == s[0], s[1:] > s[0])
                ]
                assert less + eq + more == 100
                details.append(
                    dict(
                        group=g,
                        case=m,
                        metric=c,
                        control=s[0],
                        **distribution(s[1:]),
                        lt=less,
                        eq=eq,
                        gt=more,
                    )
                )
            r = np.diff(levels, axis=1) / levels[:, :-1]
            corr = np.corrcoef(r)
            check.append(
                dict(
                    group=g,
                    case=m,
                    paired_corr=np.median(corr[1:, 1:][np.triu_indices(100, 1)]),
                    orig_corr=np.median(corr[0, 1:]),
                    annual_positive=sum(stats["annual"][1:] > 0),
                    exceed_index=sum(
                        stats["annual"][1:] > float(batch[0]["benchmark_cagr"])
                    ),
                    eligible=sum(stats["mdd"][1:] <= 0.30 + 1e-12),
                    high=sum(stats["sharpe"][1:] >= stats["sharpe"][0]),
                    both_goals=sum(
                        (stats["sharpe"][1:] >= stats["sharpe"][0])
                        & (stats["mdd"][1:] <= 0.30 + 1e-12)
                    ),
                )
            )
            for label, selection in spans.items():
                z = scan(levels, selection)
                if label in ("late", "recent"):
                    p = "2022_" if label == "late" else "2025_"
                    assert np.allclose(z["sharpe"], col(batch, p + "sharpe"))
                    assert np.allclose(z["mdd"], -col(batch, p + "drawdown"))
                metric = "total" if label.isdigit() else "annual"
                bm = scan(ref[None, :], selection)[metric][0]
                per.append(
                    dict(
                        group=g,
                        case=m,
                        span=label,
                        first=days[selection[0]],
                        last=days[selection[-1]],
                        n=len(selection),
                        benchmark=bm,
                        **{
                            prefix + suffix: val
                            for prefix, k in [
                                ("ret", "return"),
                                ("dd", "mdd"),
                                ("sr", "sharpe"),
                            ]
                            for suffix, val in quant(
                                z[metric if k == "return" else k]
                            ).items()
                        },
                        eligible=int(sum(z["mdd"][1:] <= 0.30 + 1e-12)),
                        positive=int(sum(z[metric][1:] > 0)),
                    )
                )
    for g in GROUPS:
        a, b = (series[g, m] for m in MECHANISMS)
        risk.append(
            dict(
                group=g,
                **paired(
                    *[{k: v[1:] for k, v in s.items()} for s in (a, b)],
                    *[{k: v[0] for k, v in s.items()} for s in (a, b)],
                ),
            )
        )

    def effect(label, item, new, old):
        for c in CORE:
            change = new[c][1:] - old[c][1:]
            delta.append(
                dict(
                    effect=label,
                    item=item,
                    metric=c,
                    **distribution(change),
                    higher=int(sum(change > 0)),
                    equal=int(sum(change == 0)),
                )
            )

    for m in MECHANISMS:
        effect("matched-weekly", m, series["matched", m], series["weekly", m])
    for g in GROUPS:
        effect("guard02-auction", g, series[g, "guard02"], series[g, "auction"])
    for name, tab in [
        ("periods", per),
        ("distribution", details),
        ("counts", check),
        ("paired", risk),
        ("change", delta),
    ]:
        write(root / (name + ".csv"), tab)
    print(risk)
    print(check)
    print("full path checks", len(records), len(paths))
    write_json(
        root / "settings.json",
        dict(
            argv=sys.argv,
            source=RUN_PIN,
            previous=STOPPED,
            matched_tapes=len(prior),
            plans=PIN,
            accounts=len(records),
            days=len(days),
            benchmark="H00300",
            seed=20261216,
        ),
    )


def quant(x):
    ys = x[1:]
    return {
        "0": x[0],
        "10": np.quantile(ys, 0.10),
        "50": np.median(ys),
        "90": np.quantile(ys, 0.90),
        "less": int((ys < x[0]).sum()),
    }


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
