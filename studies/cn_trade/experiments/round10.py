"""Lockstep accounts sharing only read-only market history and weekly names."""

import json
import sys
from pathlib import Path
from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import load, snap, check
from studies.cn_trade.experiments.round1 import CONFIG
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round10 import Book, GROUPS, EXITS
from vnpy_research.analytics import summarize
from vnpy_research.config import parse_config
from vnpy_research.reporting import export_market, write_json, write_csv

PLAN = "e98cddf9886a9759de2302c060ff12238c106f0749d0dd562a720d7e9fe1cc48"


def verify(run):
    check(run)
    assert digest(run / "source/experiments/round10_plan.md") == PLAN
    assert (
        digest(run.parent / "006/forward.json")
        == "b3ee399134e2527fa168822ff798dea6f68027d6bc3c1787d568c6dc322dd0a7"
    )
    for id in ("006", "013", "014"):
        assert digest(run / "inputs.json") == digest(run.parent / id / "inputs.json")
        assert (
            json.loads((run.parent / id / "design.json").read_bytes())["config"]
            == CONFIG
        )


def main(run):
    if not (run / "source/experiments/round10_plan.md").exists():
        snap(run, "experiments/round10_plan.md")
    verify(run)
    snap(
        run,
        "experiments/round10.py",
        "strategies/round10.py",
        "strategies/round2.py",
        "experiments/round2.py",
    )
    write_json(
        run / "design.json",
        dict(
            config=CONFIG,
            groups=GROUPS,
            exits=EXITS,
            cap_layers=4,
            plan=PLAN,
            python=sys.version,
            selection="cap80_v1",
            inputs=digest(run / "inputs.json"),
        ),
    )
    h, schedule = load(run)
    cfg = parse_config(CONFIG)
    (market,) = cfg.markets
    events = group_actions(h)
    books = [Book(k, g, market, cfg.strategy, h, events) for k in EXITS for g in GROUPS]
    past = h.completed(55)
    folder = run / "accounts"
    folder.mkdir()
    for i, d in enumerate(sorted(h.sessions), 1):
        h.rebase(past, d)
        bars = {s: a[d] for s, a in h.daily.items() if d in a}
        for book in books:
            book.step(d, schedule.get(d), bars, past)
        for s, b in bars.items():
            assert b.volume > 0
            past[s].append(b)
            del past[s][:-55]
        if i % 600 == 0:
            print(i, d, flush=True)
    attempts = []
    for b in books:
        result = b.finish()
        summary = summarize(result)
        fills = [r for r in b.orders if r["shares"]]
        attempts.extend(b.orders)
        if b.gap:
            summary.update(
                add_attempts=len(b.orders),
                add_fills=len(fills),
                add_rejected=sum(
                    not r["shares"] and r["date"] is not None for r in b.orders
                ),
            )
            summary["commission"] += sum(r["commission"] for r in fills)
            summary["signals"] += len(b.orders)
            summary["fills"] += len(fills)
            summary["rejected"] += summary["add_rejected"]
        export_market(folder / b.key, result, summary)
        if b.group == "A":
            files = {p.name: digest(p) for p in (folder / b.key).iterdir()}
            assert len(files) == 6
            for ref in [
                run.parent / "006/accounts/base" / b.exit,
                run.parent / "013/accounts" / b.exit,
            ]:
                assert files == {p.name: digest(p) for p in ref.iterdir()}, (b.key, ref)
                print(b.key, ref, "byte-identical")
        print(b.key, len(fills), summary["final_equity"], flush=True)
    attempts.sort(key=lambda r: (r["case"], r["signal"], r["symbol"]))
    write_csv(run / "add_attempts.csv", attempts)
    write_csv(run / "add_fills.csv", [r for r in attempts if r["shares"]])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
