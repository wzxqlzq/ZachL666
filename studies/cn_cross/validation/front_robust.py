"""Temporal sensitivity of the 11 predeclared fixed-budget accounts.

The after-2021 segment has been studied previously. This retrospective split
tests rank persistence on the same history. The policy choice uses only the
first segment and both segments use the original continuous account path.
"""

import csv
import gzip
import json
from pathlib import Path
import sys

import numpy as np

from studies.cn_cross.experiments.drawdown import INITIAL, ROOT, write
from studies.cn_cross.validation.metrics import performance, sharpe
from studies.manage import verify


MODES = ("UE", "LE", "UT", "LT", "UH", "LH", "UK", "LK", "UB", "LB", "US")
CASES = "ABCDEF"
LIMIT = 0.30
FIELDS = ("sharpe", "annual", "drawdown")


def read_curve(root, case, mode):
    source = root / "accounts" / mode / case / "daily.csv.gz"
    days = []
    levels = [INITIAL]
    with gzip.open(source, "rt", encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            days.append(row["day"])
            levels.append(float(row["nav"]))
    assert len(days) == 2417 and days == sorted(set(days))
    assert days[0] == "2017-01-03" and days[-1] == "2026-12-16"
    assert days[1216] == "2021-12-31" and days[1217].startswith("2022-")
    levels = np.array(levels)
    assert np.isfinite(levels).all() and levels.min() > 0
    return days, levels


def ranking(case, period, levels, returns, start, end):
    ranked = []
    for j, mode in enumerate(MODES):
        # Each segment includes the preceding close in its drawdown peaks.
        perf = performance(levels[start : end + 1, j], returns[start:end, j])
        assert np.isfinite(perf["sharpe"])
        ok = int(perf["drawdown"] >= -LIMIT)
        ranked.append(
            dict(
                case=case,
                period=period,
                mode=mode,
                rank=0,
                ok=ok,
                eligible_rank=0,
                chosen=0,
                **{k: perf[k] for k in (*FIELDS, "days", "opening", "end")},
            )
        )
    # Stable sorting breaks exact ties in the predeclared MODES order.
    ranked.sort(key=lambda row: row["sharpe"], reverse=True)
    eligible = 0
    for rank, row in enumerate(ranked, start=1):
        row["rank"] = rank
        if row["ok"]:
            eligible += 1
            row["eligible_rank"] = eligible
    return ranked


def split(case, levels, returns, cut):
    pre = ranking(case, "pre", levels, returns, 0, cut)
    candidates = [row for row in pre if row["ok"]]
    selected = candidates[0]["mode"] if candidates else ""
    post = ranking(case, "post", levels, returns, cut, len(returns))
    after = {row["mode"]: row for row in post}
    for row in pre:
        check = after[row["mode"]]
        assert row["end"] == check["opening"]
        row["chosen"] = check["chosen"] = int(row["mode"] == selected)
    result = dict(case=case, selected=selected, eligible_pre=len(candidates))
    for label, row in (
        ("pre", candidates[0] if selected else {}),
        ("post", after.get(selected, {})),
    ):
        for field in FIELDS:
            result[f"{label}_{field}"] = row.get(field)
    result["post_rank"] = after.get(selected, {}).get("rank")
    result["post_ok"] = after.get(selected, {}).get("ok")
    for mode in ("UE", "US"):
        for field in FIELDS:
            result[f"{mode.lower()}_{field}"] = after[mode][field]
    for mode in ("UE", "US"):
        result[f"delta_{mode.lower()}"] = (
            after[selected]["sharpe"] - after[mode]["sharpe"] if selected else None
        )
    return result, pre + post


def omit_years(days, returns):
    """Remove each year's original daily returns, without creating a price jump."""
    years = np.array([int(day[:4]) for day in days])
    full = dict(zip(MODES, sharpe(returns), strict=True))
    result = []
    for year in range(2017, 2027):
        keep = years != year
        assert not keep.all()
        remaining = int(keep.sum())
        scores = dict(zip(MODES, sharpe(returns[keep]), strict=True))
        for trial in ("LH", "LK", "LB"):
            for base in ("U" + trial[1], "LE", "US"):
                delta = scores[trial] - scores[base]
                full_delta = full[trial] - full[base]
                result.append(
                    dict(
                        case="D",
                        trial=trial,
                        base=base,
                        year=year,
                        removed=len(days) - remaining,
                        remaining=remaining,
                        trial_sharpe=scores[trial],
                        base_sharpe=scores[base],
                        delta=delta,
                        full_delta=full_delta,
                        change=delta - full_delta,
                    )
                )
    return result


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert root.name.isdigit() and not root.is_symlink()
    info = json.loads((root / "run.json").read_bytes())
    assert info["study"] == "cn_cross" and info["run"] == root.name
    assert info["references"] == verify("cn_cross")
    design = json.loads((root / "design.json").read_bytes())
    assert set(MODES) <= set(design["policies"])
    assert set(CASES) == set(design["pools"])
    reference_days = None
    selected, ranks, omit = [], [], []
    for case in CASES:
        curves = []
        for mode in MODES:
            days, levels = read_curve(root, case, mode)
            if reference_days is None:
                reference_days = days
            assert reference_days == days
            curves.append(levels)
        levels = np.column_stack(curves)
        returns = np.diff(levels, axis=0) / levels[:-1]
        row, segment_ranks = split(case, levels, returns, 1217)
        selected.append(row)
        ranks.extend(segment_ranks)
        if case == "D":
            omit = omit_years(reference_days, returns)
    assert (len(selected), len(ranks), len(omit)) == (6, 132, 90)
    dest = root / "robust"
    dest.mkdir()
    for name, rows in (("selection", selected), ("ranks", ranks), ("omit", omit)):
        write(dest / (name + ".csv"), rows)
        print(name, len(rows))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
