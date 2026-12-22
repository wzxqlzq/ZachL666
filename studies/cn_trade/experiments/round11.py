"""Lockstep accounts sharing only read-only market history and weekly names."""

import json
import sys
from pathlib import Path
from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import load, snap, check
from studies.cn_trade.experiments.round1 import CONFIG
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round11 import Book, GROUPS, EXITS
from vnpy_research.analytics import summarize
from vnpy_research.config import parse_config
from vnpy_research.reporting import export_market, write_json, write_csv

PLAN = "431c2432c8b4a1b81fda32fa16c51464bf7d36e391a9f6c51be61ac49f9fdb2e"


def verify(run):
    check(run)
    assert digest(run / "source/experiments/round11_plan.md") == PLAN
    assert (
        digest(run.parent / "006/forward.json")
        == "b3ee399134e2527fa168822ff798dea6f68027d6bc3c1787d568c6dc322dd0a7"
    )
    for id in ("006", "017"):
        assert digest(run / "inputs.json") == digest(run.parent / id / "inputs.json")
        assert (
            json.loads((run.parent / id / "design.json").read_bytes())["config"]
            == CONFIG
        )

    assert (
        digest(run.parent / "017/SHA256SUMS")
        == "ac964c18c9105c970a037b8c61c6168d5840c5cf6ca9aa7c5f6a169c28ba3106"
    )


def setup(run):
    if not (run / "source/experiments/round11_plan.md").exists():
        snap(run, "experiments/round11_plan.md")
    verify(run)
    snap(
        run,
        "experiments/round11.py",
        "strategies/round11.py",
        "strategies/round10.py",
        "strategies/round2.py",
        "experiments/round2.py",
    )
    write_json(
        run / "design.json",
        dict(
            config=CONFIG,
            groups=GROUPS,
            fields=["risk", "interval_N", "raise_from_layer", "allow_negative_cash"],
            interest_rate=0,
            exits=EXITS,
            cap_layers=4,
            plan=PLAN,
            python=sys.version,
            selection="cap80_v1",
            inputs=digest(run / "inputs.json"),
        ),
    )
    (run / "accounts").mkdir()


def main(run, k):
    assert k in EXITS
    if k == "S0":
        setup(run)
    verify(run)
    for path in ["strategies/round11.py", "experiments/round11.py"]:
        assert digest(run / "source" / path) == digest(Path("studies/cn_trade") / path)
    h, schedule = load(run)
    cfg = parse_config(CONFIG)
    (market,) = cfg.markets
    events = group_actions(h)
    books = [Book(k, g, market, cfg.strategy, h, events) for g in GROUPS]
    past = h.completed(55)
    folder = run / "accounts"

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
        if b.group in {"Half", "C", "D"}:
            ref = run.parent / "017/accounts" / b.key
            files = {p.name: digest(p) for p in (folder / b.key).iterdir()}
            assert len(files) == 6 and files == {
                p.name: digest(p) for p in ref.iterdir()
            }, b.key
            print(b.key, "017 byte-identical", flush=True)
        print(
            b.key,
            len(fills),
            summary["final_equity"],
            "min equity",
            min(r["equity"] for r in result.account.curve),
            flush=True,
        )
    tmp = run / "tmp/first.csv"
    if k == "S0":
        write_csv(tmp, attempts)
        return
    from studies.cn_trade.validation.round1 import rows

    attempts.extend(rows(tmp))
    attempts.sort(key=lambda r: (r["case"], str(r["signal"]), r["symbol"]))
    write_csv(run / "add_attempts.csv", attempts)
    write_csv(run / "add_fills.csv", [r for r in attempts if int(r["shares"])])
    originals = [
        r for r in rows(run.parent / "017/add_attempts.csv") if r["group"] in ("C", "D")
    ]
    assert originals == [
        r for r in rows(run / "add_attempts.csv") if r["group"] in ("C", "D")
    ]
    print("Matched all 017 comparable addon attempts", len(originals))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
