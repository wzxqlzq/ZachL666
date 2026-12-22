"""Paired inference on fixed accounts, cash starts and cost scenarios."""

from itertools import combinations
from io import StringIO, BytesIO
import csv
from pathlib import Path
import sys
import json
from zipfile import ZipFile
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.validation.pyramid_stats import resample
from studies.cn_cross.validation.metrics import sharpe, performance, BLOCKS, DRAWS, SEED
from vnpy_research.reporting import write_json
from .paired import ROOT, KEYS, ARCHIVE, MECHANISMS, validate_pairs
from .neighbours import VARIANTS

PARENTS = {
    "051": "83c7f2f04a779171d0975488152c70f71e33fbab7ca266c38a493220cba1938e",
    "052": "98e1668f63d0164c8af8ea64a91e9f5d2950c9c21288c82c9c222912c9f3df02",
    "053": "06a4d97c11db9e50ed7e7b19ed5a86ccb3e516d560bf6ba8d0dcb3001bcaa6fa",
    "054": "616cc2a7ffcede564ff1ffcdd7dd338f12dbbe625112b07754591286b26cf77a",
}
BASE = "051"
EXTRA = "054"
CASES = [(k, m) for m in MECHANISMS for k in KEYS]
STRESS = {
    "main": ("auction", "guard02"),
    "slip10": ("slip10", "guard02_slip10"),
    "cap03": ("capacity03", "guard02_cap03"),
    "cap01": ("capacity01", "guard02_cap01"),
    "cap03_double": ("base_cap03_slip10", "guard02_cap03_slip10"),
    "cap01_double": ("base_cap01_slip10", "guard02_cap01_slip10"),
}


def rank(rows):
    ordered = sorted(rows, key=lambda row: -float(row["sharpe"]))
    order = 0
    for row in ordered:
        eligible = float(row["drawdown"]) >= -0.30 - 1e-12
        order += int(eligible)
        row.update(eligible=int(eligible), rank=order if eligible else 0)
    return ordered


def paired(matrix):
    observed = sharpe(matrix)
    pairs = [((k, m), (j, m)) for m in MECHANISMS for k, j in combinations(KEYS, 2)]
    pairs += [((k, "guard02"), (k, "auction")) for k in KEYS]
    a, b = np.array([[CASES.index(x), CASES.index(y)] for x, y in pairs]).T
    diff = observed[a] - observed[b]
    for block in BLOCKS:
        simulated = resample(matrix, block)
        delta = simulated[a] - simulated[b]
        assert delta.shape == (9, DRAWS)
        radius = np.quantile(np.max(np.abs(delta - diff[:, None]), axis=0), 0.95)
        for i, ((k, m), (j, t)) in enumerate(pairs):
            low, high = np.quantile(delta[i], [0.025, 0.975])
            yield dict(
                block=block,
                strategy=k,
                case=m,
                other=j,
                against=t,
                diff=diff[i],
                low=low,
                high=high,
                lower=diff[i] - radius,
                upper=diff[i] + radius,
            )


def window_rows(days, paths, spans):
    for name, a, b in spans:
        for m in MECHANISMS:
            rows = []
            for k in KEYS:
                nav = paths[k, m][a : b + 1]
                r = np.diff(nav) / nav[:-1]
                rows.append(
                    dict(
                        window=name,
                        start=days[a],
                        end_date=days[b - 1],
                        strategy=k,
                        case=m,
                        **performance(nav, r),
                    )
                )
            yield from rank(rows)


def drawdown(days, path):
    end = int(np.argmin(path / np.maximum.accumulate(path)))
    start = int(np.argmax(path[: end + 1]))
    rec = next((t for t in range(end + 1, len(path)) if path[t] >= path[start]), None)
    return dict(
        peak=days[start - 1] if start else "initial",
        bottom=days[end - 1],
        recovery=days[rec - 1] if rec else "open",
        duration=(rec or len(days)) - start,
    )


def costs(archive, paths):
    assert digest(archive) == ARCHIVE
    samples = {}
    with ZipFile(archive) as z:
        for run in ("047", "049"):
            with np.load(BytesIO(z.read(run + "/curves.npz"))) as curves:
                for x in csv.DictReader(
                    StringIO(z.read(run + "/accounts.csv").decode("utf-8-sig"))
                ):
                    if x["case"] in ("original", "known_open", "guard05", "repeat"):
                        continue
                    k, m = x["strategy"], x["case"]
                    nav = np.r_[INITIAL, curves[k + "__" + m]]
                    if m in MECHANISMS:
                        assert np.array_equal(nav, paths[k, m])
                    metrics = performance(nav, np.diff(nav) / nav[:-1])
                    assert all(abs(v - float(x[n])) < 1e-10 for n, v in metrics.items())
                    samples[k, m] = dict(
                        **metrics, later=x["later"], recent=x["recent"]
                    )
    for name, modes in STRESS.items():
        for m, t in zip(MECHANISMS, modes, strict=True):
            yield from rank(
                [dict(variant=name, strategy=k, case=m, **samples[k, t]) for k in KEYS]
            )


def check_rows(folder, scenarios, days):
    scores = read(folder / "scores.csv")
    assert validate_pairs(scores) == set(scenarios)
    checks = read(folder / "checks.csv")
    assert validate_pairs(checks) == set(scenarios)
    assert all(
        int(x["days"]) == len(days) and float(x["max_error"]) < 1e-5 for x in checks
    )
    scores = {(x["strategy"], x["case"], x["variant"]): x for x in scores}
    with np.load(folder / "curves.npz") as z:
        for key, x in scores.items():
            a = days.index(x["start"])
            nav = np.r_[INITIAL, z["__".join(key)]]
            assert len(nav) == len(days) + 1 and np.all(nav[: a + 1] == INITIAL)
            nav = nav[a:]
            metrics = performance(nav, np.diff(nav) / nav[:-1])
            assert all(abs(v - float(x[n])) < 1e-10 for n, v in metrics.items())
    return scores


def calculate(root, archive):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    for counter, expected in PARENTS.items():
        assert seal(ROOT / counter)[0] == expected
    a, b = ROOT / BASE, ROOT / EXTRA
    days = json.loads((a / "days.json").read_bytes())
    assert (
        days == sorted(set(days)) == json.loads((b / "days.json").read_bytes())
        and len(days) == 2417
    )
    assert read(a / "reproduced.csv") == read(b / "reproduced.csv")
    primary = check_rows(a, ("main", "cash2022", "cash2025"), days)
    other = check_rows(b, VARIANTS, days)
    paths = {}
    with np.load(a / "curves.npz") as x, np.load(b / "curves.npz") as y:
        for k, m in CASES:
            name = "__".join((k, m, "main"))
            assert np.array_equal(x[name], y[name])
            assert primary[k, m, "main"] == other[k, m, "main"]
            paths[k, m] = np.r_[INITIAL, x[name]]
    r = np.column_stack([np.diff(z) / z[:-1] for z in paths.values()])
    write(root / "intervals.csv", list(paired(r)))
    months = sorted({d[:7] for d in days})[:-1]
    starts = {
        month: next(i for i, d in enumerate(days) if d.startswith(month))
        for month in months + ["2026-12"]
    }
    spans = [
        (
            m,
            starts[months[i - 35]],
            starts[months[i + 1] if i + 1 < len(months) else "2026-12"],
        )
        for i, m in enumerate(months)
        if i >= 35
    ]
    assert len(spans) == 84 and days[spans[-1][-1]][:7] == "2026-12"
    rolling = list(window_rows(days, paths, spans))
    write(root / "rolling.csv", rolling)

    def pos(y):
        return starts[str(y) + "-01"]

    spans = [
        (str(y), pos(y), pos(y + 1) if y < 2026 else len(days))
        for y in range(2017, 2027)
    ]
    spans += [
        ("2017-21", 0, pos(2022)),
        ("2022+", pos(2022), len(days)),
        ("2025+", pos(2025), len(days)),
    ]
    periods = list(window_rows(days, paths, spans))
    write(root / "segments.csv", periods)
    stress = list(costs(archive, paths))
    assert validate_pairs(stress) == set(STRESS)
    write(root / "stress.csv", stress)
    accounts = []
    for k, m in CASES:
        row = primary[k, m, "main"]
        roll = [x for x in rolling if x["strategy"] == k and x["case"] == m]
        pressure = [x for x in stress if x["strategy"] == k and x["case"] == m]
        seg = {x["window"]: x for x in periods if x["strategy"] == k and x["case"] == m}
        for start, label in [("2022+", "later"), ("2025+", "recent")]:
            assert abs(seg[start]["sharpe"] - float(row[label])) < 1e-10
        accounts.append(
            dict(
                **row,
                **drawdown(days, paths[k, m]),
                earlier=seg["2017-21"]["sharpe"],
                cash2022=primary[k, m, "cash2022"]["sharpe"],
                cash2025=primary[k, m, "cash2025"]["sharpe"],
                wins=sum(x["rank"] == 1 for x in roll),
                windows=len(roll),
                minrolling=min(x["sharpe"] for x in roll),
                worst_window_dd=min(x["drawdown"] for x in roll),
                stresswins=sum(x["rank"] == 1 for x in pressure),
                minstress=min(x["sharpe"] for x in pressure),
                worst_stress_dd=min(x["drawdown"] for x in pressure),
            )
        )
    write(
        root / "accounts.csv",
        [x for m in MECHANISMS for x in rank([t for t in accounts if t["case"] == m])],
    )
    side = []
    for variant in VARIANTS:
        for k in KEYS:
            x, y = [other[k, m, variant] for m in MECHANISMS]
            a1, g1 = [float(other[k, m, "main"]["sharpe"]) for m in MECHANISMS]
            s, t = float(x["sharpe"]), float(y["sharpe"])
            side.append(
                dict(
                    strategy=k,
                    variant=variant,
                    auction=s,
                    guard02=t,
                    auction_dd=x["drawdown"],
                    guard_dd=y["drawdown"],
                    floor=min(s, t),
                    worst=min(float(x["drawdown"]), float(y["drawdown"])),
                    eligible=min(int(x["eligible"]), int(y["eligible"])),
                    change_a=s - a1,
                    change_g=t - g1,
                    better=int(s > a1 and t > g1),
                    later_min=min(float(x["later"]), float(y["later"])),
                    recent_min=min(float(x["recent"]), float(y["recent"])),
                )
            )
    write(root / "both.csv", side)
    write_json(
        root / "inference.json",
        dict(
            parents=PARENTS,
            archive=ARCHIVE,
            seed=SEED,
            draws=DRAWS,
            blocks=BLOCKS,
            script=digest(Path(__file__)),
            argv=sys.argv,
        ),
    )
    print(
        "validated", len(accounts), len(rolling), len(periods), len(stress), len(side)
    )


if __name__ == "__main__":
    calculate(Path(sys.argv[1]), Path(sys.argv[2]))
