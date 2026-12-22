"""Replay the two schedules, with and without delayed reuse of early sale cash."""

from collections import defaultdict
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import PIN
from studies.cn_cross.experiments.replay import (
    CODE,
    ROOT,
    REF,
    PIT_SHA,
    PICKS,
    history,
    verify_pit,
    parse_config,
)
from studies.cn_cross.strategies.reinvest import Replay
from vnpy_research.analytics import summarize
from vnpy_research.reporting import export_market, write_csv, write_json


def run(prior, run, data):
    assert (
        __debug__
        and run.resolve().parent == ROOT.resolve()
        and run.name.isdigit()
        and not run.is_symlink()
    )
    assert prior == ROOT / "004" and prior.resolve() != run.resolve()
    assert json.loads((run / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    archive = prior / "CSI300_cross_risk.zip"
    assert digest(archive) == PIN
    with ZipFile(archive) as z:
        for row in z.read("SHA256SUMS").decode().splitlines():
            sha, name = row.split("  ", 1)
            assert digest(Path(name)) == sha
    assert digest(data / "manifest.json") == PIT_SHA
    verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
    for k, v in PICKS.items():
        assert digest(REF / k / "selections.csv") == v
    for name in ["experiments", "strategies", "references"]:
        shutil.copytree(
            CODE / name,
            run / "source" / name,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    cfg = json.loads((CODE / "experiments/config.json").read_bytes())
    assert cfg == json.loads((prior / "design.json").read_bytes())["config"]
    config = parse_config(cfg)
    h, pools = history(data, run, config)
    assert json.loads((run / "inputs.json").read_bytes()) == json.loads(
        (prior / "inputs.json").read_bytes()
    )
    settings = {"base": "ABCD", "hold": "BD", "local": "BD"}
    write_json(
        run / "design.json",
        dict(
            plan=digest(run / "plan.md"),
            cfg=cfg,
            accounts=settings,
            archive=PIN,
            command=sys.argv,
            python=sys.version,
            script=digest(Path(__file__)),
        ),
    )
    events = defaultdict(list)
    for day in sorted(h.actions):
        for a in h.actions[day]:
            events[a.symbol].append(a)
    books = {}
    for tag, cases in settings.items():
        for k in cases:
            pool = pools["cap_v1" if k in "AB" else "r4_v1"]
            books[tag, k] = Replay(config, h, pool, k, tag, events)
    past = h.completed(55)
    for day in sorted(h.sessions):
        h.rebase(past, day)
        bars = {s: daily[day] for s, daily in h.daily.items() if day in daily}
        for obj in books.values():
            obj.step(day, bars, past)
        for s, b in bars.items():
            past[s].append(b)
            del past[s][:-55]
    checked = []
    (run / "accounts").mkdir()
    (run / "flows").mkdir()
    for tag in settings:
        (run / "accounts" / tag).mkdir()
    for (tag, k), obj in books.items():
        result = obj.finish()
        folder = run / "accounts" / tag / k
        summary = summarize(result)
        export_market(folder, result, summary)
        if tag == "base":
            for f in sorted(folder.iterdir()):
                assert digest(f) == digest(prior / "accounts/base" / k / f.name), f
                checked.append(dict(case=k, name=f.name, sha=digest(f)))
        write_csv(
            run / "flows" / f"{tag}_{k}_clocks.csv",
            [asdict(c) for c in obj.clocks.values()],
        )
        write_csv(run / "flows" / f"{tag}_{k}_cash.csv", obj.log)
        print(tag, k, len(obj.clocks), summary["sharpe"])
    assert len(checked) == 24
    write_csv(run / "checked.csv", checked)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
