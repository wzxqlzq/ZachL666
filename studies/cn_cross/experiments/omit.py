"""Replay every primary refill once with only its parent holding ineligible."""

from collections import defaultdict
from datetime import date
import gc
import json
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.replay import ROOT, CODE, REF, PIT_SHA, history
from studies.cn_cross.strategies.refill import CASES, Refill
from vnpy_research.config import parse_config
from vnpy_research.reporting import write_json, export_market, write_csv
from vnpy_research.analytics import summarize
from vnpy_research.data.pit import verify as verify_pit

PIN9 = "eecb5decd8c61bc7530f6d9ef3028816c13656bf98de081efd452553c5c43a1d"


class OmitOne(Refill):
    def step(self, day, bars, past):
        super().step(day, bars, past)
        symbol, entry = self.excluded
        if symbol in self.waiting and self.original[symbol].entry == entry:
            del self.waiting[symbol]


def check9(src):
    assert src == ROOT / "009"
    bundle = src / "CSI300_refill.zip"
    assert digest(bundle) == PIN9
    with ZipFile(bundle) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, name = line.split("  ", 1)
            assert digest(src / name) == sha, name


def run(src, out, data):
    assert __debug__ and out.resolve().parent == ROOT.resolve() and not out.is_symlink()
    meta = json.loads((out / "run.json").read_bytes())
    assert meta["references"] == verify("cn_cross") and meta["run"] == out.name
    check9(src)
    assert digest(data / "manifest.json") == PIT_SHA
    verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
    for sub in ("references", "experiments", "strategies"):
        shutil.copytree(
            CODE / sub,
            out / "source" / sub,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    spec = json.loads((src / "design.json").read_bytes())
    raw = spec["cfg"]
    assert raw == json.loads((CODE / "experiments/config.json").read_bytes())
    cfg = parse_config(raw)
    write_json(
        out / "design.json",
        dict(
            cfg=raw,
            pools=spec["pools"],
            argv=sys.argv,
            python=sys.version,
            source=PIN9,
            plan=digest(out / "plan.md"),
        ),
    )
    h, schedules = history(
        data, out, cfg, extra_schedules={"tw_v1": REF / "tw_v1/TW8.csv"}
    )
    assert digest(out / "bars.npy") == digest(src / "bars.npy")
    events = defaultdict(list)
    for d in sorted(h.actions):
        for a in h.actions[d]:
            events[a.symbol].append(a)
    target = [
        r
        for r in read(src / "audit/trades.csv")
        if r["mode"] == "refill" and r["add_day"]
    ]
    assert (
        len(target)
        == len({(t["case"], t["symbol"], t["entry"]) for t in target})
        == 145
    )
    tickets = [dict(id=f"{i:03}", **t) for i, t in enumerate(target, 1)]
    write(out / "cases.csv", tickets)
    (out / "accounts").mkdir()
    for k in CASES:
        schedule = schedules[spec["pools"][k]]
        group = {}
        for t in tickets:
            if t["case"] != k:
                continue
            account = OmitOne(cfg, h, schedule, events, k, "refill")
            account.excluded = (t["symbol"], date.fromisoformat(t["entry"]))
            group[t["id"]] = account
        past = h.completed(55)
        for d in sorted(h.sessions):
            h.rebase(past, d)
            bars = {s: daily[d] for s, daily in h.daily.items() if d in daily}
            for account in group.values():
                account.step(d, bars, past)
            for s, bar in bars.items():
                past[s].append(bar)
                del past[s][:-55]
        for key, account in group.items():
            dest = out / "accounts" / key
            res = account.finish()
            stats = summarize(res)
            stats["all_commission"] = stats["commission"] + sum(
                r["fee"] for r in account.log
            )
            export_market(dest, res, stats)
            write_csv(dest / "refills.csv", account.log)
        print(k, len(group), flush=True)
        del group, account, res
        gc.collect()


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
