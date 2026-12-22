"""Replay the predeclared per-layer policies against the frozen cross-study history."""

from collections import defaultdict
from pathlib import Path
import gc
import sys
import json
from hashlib import sha256
import shutil
from zipfile import ZipFile
import numpy as np
import duckdb
from studies.cn_cross.experiments.replay import CODE, ROOT, REF, history, PIT_SHA
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.strategies.dual import Dual, GRID
from studies.cn_cross.strategies.funding import Budget
from studies.manage import verify, digest
from vnpy_research.config import parse_config
from vnpy_research.analytics import summarize
from vnpy_research.data.pit import verify as verify_pit
from vnpy_research.reporting import export_market, write_csv, write_json

PINS = {
    "016": (
        "CSI300_funding.zip",
        "7aaa4d87095e0d891b305392e8fad52fc17df0a71ec54802707e05a1ba790544",
    ),
    "017": (
        "CSI300_funding_compare.zip",
        "6475478d82058cc0efc365080574b685d119abd9a5e45ae153e4b2c4d52a1c2d",
    ),
}


def frozen(key):
    filename, pin = PINS[key]
    path = ROOT / key / filename
    assert digest(path) == pin
    return ZipFile(path)


def run(out, data):
    meta = json.loads((out / "run.json").read_bytes())
    assert (
        __debug__
        and out.resolve().parent == ROOT.resolve()
        and meta["references"] == verify("cn_cross")
    )
    pins = {}
    for key in PINS:
        with frozen(key) as z:
            if key == "016":
                prior = json.loads(z.read("inputs.json"))
                cfg = json.loads(z.read("design.json"))
            for row in z.read("SHA256SUMS").decode().splitlines():
                sha, p = row.split("  ", 1)
                if p.startswith(("accounts/FP050/", "accounts/limit050")):
                    assert sha256(z.read(p)).hexdigest() == sha
                    pins[p] = sha
    raw = cfg["config"]
    pools = cfg["pools"]
    assert digest(data / "manifest.json") == PIT_SHA and raw == json.loads(
        (CODE / "experiments/config.json").read_bytes()
    )
    for sub in ("experiments", "strategies", "references"):
        shutil.copytree(
            CODE / sub,
            out / "source" / sub,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    write_json(
        out / "design.json",
        dict(
            parent=PINS,
            policies=GRID,
            config=raw,
            pools=pools,
            plan=digest(out / "plan.md"),
            argv=sys.argv,
            python=sys.version,
            duckdb=duckdb.__version__,
            numpy=np.__version__,
        ),
    )
    with exclusive():
        verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
        h, schedules = history(
            data,
            out,
            parse_config(raw),
            extra_schedules={"tw_v1": REF / "tw_v1/TW8.csv"},
        )
    assert digest(out / "bars.npy") == prior["bar_sha"]
    assert (
        json.loads((out / "inputs.json").read_bytes())["schedules"]
        == prior["schedules"]
    )
    events = defaultdict(list)
    for d in sorted(h.actions):
        for event in h.actions[d]:
            events[event.symbol].append(event)
    dest = out / "accounts"
    dest.mkdir()
    verified = []

    def batch(modes):
        books = {}
        for m in modes:
            rate = GRID[m]["risks"][0] if m in GRID else 0.005
            conf = parse_config(
                dict(raw, strategy=dict(raw["strategy"], risk_per_trade=rate))
            )
            if m in GRID:
                (dest / m).mkdir()
            for k, ref in pools.items():
                account = Dual if m in GRID else Budget
                books[m, k] = account(
                    conf,
                    h,
                    schedules[ref],
                    events,
                    k,
                    "cap20" if m == "limit050" else m,
                )
        past = h.completed(55)
        for d in sorted(h.sessions):
            h.rebase(past, d)
            bars = {s: daily[d] for s, daily in h.daily.items() if d in daily}
            for a in books.values():
                a.step(d, bars, past)
                assert a.a.cash >= 0 and a.a.equity > 0
            for s, b in bars.items():
                past[s].append(b)
                del past[s][:-55]
        for (m, k), a in books.items():
            result = a.finish()
            stats = summarize(result)
            stats["all_commission"] = stats["commission"] + sum(r["fee"] for r in a.log)
            folder = dest / m / k if m in GRID else out / "tmp" / (m + k)
            export_market(folder, result, stats)
            if a.log:
                write_csv(folder / "adds.csv", a.log)
            if m not in GRID:
                for item in sorted(folder.iterdir()):
                    if item.name == "summary.json":
                        continue
                    key = (
                        (
                            "accounts/FP050/" + k
                            if m == "FP050"
                            else "accounts/limit050" + k
                        )
                        + "/"
                        + item.name
                    )
                    assert pins[key] == digest(item), key
                    verified.append(dict(mode=m, case=k, path=key, sha=pins[key]))
            print(
                m,
                k,
                round(stats["annualized_pct"], 3),
                round(stats["sharpe"], 4),
                round(stats["max_drawdown_pct"], 3),
                sum(t["qty"] > 0 for t in a.log),
            )

    modes = ["FP050", "limit050", *GRID]
    for i in range(0, len(modes), 4):
        with exclusive():
            batch(modes[i : i + 4])
            gc.collect()
    assert len(verified) == 72
    write_csv(out / "verified.csv", verified)
    print("verified", len(verified))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
