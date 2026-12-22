"""Cross the three lists, two exits, and four capital allocation policies."""

from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile
import json
import shutil
import sys
import numpy as np
import duckdb
from studies.manage import verify, digest
from studies.cn_cross.experiments.drawdown import PIN
from studies.cn_cross.experiments.replay import CODE, REF, ROOT, PICKS, PIT_SHA, history
from studies.cn_cross.strategies.refill import MODES, CASES, Refill
from vnpy_research.analytics import summarize
from vnpy_research.reporting import write_json, write_csv, export_market
from vnpy_research.data.pit import verify as verify_pit
from vnpy_research.config import parse_config
from vnpy_research.random_control import read


def daily_ranks(ref, sessions):
    key, path = {
        "r4_v1": ("R4_long", "selections.csv"),
        "tw_v1": ("TW8", "TW8.csv"),
    }[ref]
    frozen = [r for r in read(REF / "ranking_v1/base_weekly.csv") if r["key"] == key]
    assert len(frozen) == 510
    ranks = {}
    for row, old in zip(frozen, read(REF / ref / path), strict=True):
        assert row["asof"] == old["as_of"] < row["week"] == old["effective"]
        names = row["ordered"].split(",")
        assert len(names) == 10 and set(names) == set(old["symbols"].split(","))
        ranks[row["week"]] = dict(zip(names, range(1, 11), strict=True))
    active = {}
    result = {}
    for day in sorted(sessions):
        active = ranks.get(str(day), active)
        assert len(active) == 10
        result[str(day)] = active
    return result


def main(src, out, data, *, stress=False):
    modes = ("base", "refill", "skip", "rank", "both") if stress else MODES
    assert (
        __debug__
        and src == ROOT / "004"
        and out.resolve().parent == ROOT.resolve()
        and out.name.isdigit()
    )
    assert not out.is_symlink() and out.resolve() != src.resolve()
    info = json.loads((out / "run.json").read_bytes())
    assert info["references"] == verify("cn_cross") and info["run"] == out.name
    assert digest(data / "manifest.json") == PIT_SHA
    verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
    assert digest(src / "CSI300_cross_risk.zip") == PIN
    with ZipFile(src / "CSI300_cross_risk.zip") as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, path = line.split("  ", 1)
            assert digest(Path(path)) == sha
    for key, sha in PICKS.items():
        assert digest(REF / key / "selections.csv") == sha
    tw = REF / "tw_v1"
    assert (
        digest(tw / "TW8.csv")
        == "9dd570057fb25712bfc2822bdadbde305fe3683f4f3a4a9415c821cebd166589"
    )
    for sub in ["experiments", "references", "strategies"]:
        shutil.copytree(
            CODE / sub,
            out / "source" / sub,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    raw = json.loads((CODE / "experiments/config.json").read_bytes())
    assert raw == json.loads((src / "design.json").read_bytes())["config"]
    cfg = parse_config(raw)
    pools = {
        k: ("cap_v1" if k in "AB" else "r4_v1" if k in "CD" else "tw_v1") for k in CASES
    }
    write_json(
        out / "design.json",
        dict(
            cfg=raw,
            argv=sys.argv,
            source=PIN,
            plan=digest(out / "plan.md"),
            python=sys.version,
            pools=pools,
            policies=modes,
            stress=stress,
            scope={m: "CDEF" if m in ("rank", "both") else CASES for m in modes},
            numpy=np.__version__,
            duckdb=duckdb.__version__,
        ),
    )
    h, schedules = history(data, out, cfg, extra_schedules={"tw_v1": tw / "TW8.csv"})
    events = defaultdict(list)
    for day in sorted(h.actions):
        for action in h.actions[day]:
            events[action.symbol].append(action)
    print(len(h.sessions), len(h.daily))
    ranks = (
        {ref: daily_ranks(ref, h.sessions) for ref in ("r4_v1", "tw_v1")}
        if stress
        else {}
    )
    accounts = {
        (mode, k): Refill(
            cfg,
            h,
            schedules[pools[k]],
            events,
            k,
            mode,
            ranks[pools[k]] if mode in ("rank", "both") else None,
        )
        for mode in modes
        for k in CASES
        if k not in "AB" or mode not in ("rank", "both")
    }
    past = h.completed(55)
    for d in sorted(h.sessions):
        h.rebase(past, d)
        bars = {s: daily[d] for s, daily in h.daily.items() if d in daily}
        for obj in accounts.values():
            obj.step(d, bars, past)
        for s, bar in bars.items():
            past[s].append(bar)
            del past[s][:-55]
    (out / "accounts").mkdir()
    for mode in modes:
        (out / "accounts" / mode).mkdir()
    checked = []
    for (mode, k), obj in accounts.items():
        folder = out / "accounts" / mode / k
        res = obj.finish()
        stats = summarize(res)
        if mode != "base":
            fills = [r for r in obj.log if r["qty"] > 0]
            stats.update(
                refill_attempts=len(obj.log),
                refill_fills=len(fills),
                refill_commission=sum(r["fee"] for r in fills),
                all_commission=stats["commission"] + sum(r["fee"] for r in fills),
            )
        export_market(folder, res, stats)
        if mode == "base" and k != "F":
            for f in sorted(folder.iterdir()):
                if k == "E" and f.name == "summary.json":
                    continue
                source = (tw if k == "E" else src / "accounts/base" / k) / f.name
                assert digest(f) == digest(source), f
                checked.append(dict(case=k, file=f.name, sha=digest(f)))
        if obj.log:
            write_csv(folder / "refills.csv", obj.log)
        print(
            mode,
            k,
            stats.get("refill_fills", 0),
            round(stats["annualized_pct"], 3),
            round(stats["sharpe"], 3),
            round(stats["max_drawdown_pct"], 3),
        )
    assert len(checked) == 29
    write_csv(out / "verified.csv", checked)


if __name__ == "__main__":
    assert len(sys.argv) == 4 or (len(sys.argv) == 5 and sys.argv[4] == "--stress")
    main(*map(Path, sys.argv[1:4]), stress=len(sys.argv) == 5)
