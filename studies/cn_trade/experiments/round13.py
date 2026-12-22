"""One market replay per short batch, writing only compressed account ledgers."""

from pathlib import Path
import csv
import gzip
import json
import sys
from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import check, snap, load
from studies.cn_trade.experiments.round1 import CONFIG
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round13 import Book, SCHEMES, EXITS, WEIGHTS
from vnpy_research.config import parse_config

PLAN = "a2f895d2ee74db910e654080025b5a95cd2da9c47621161bbb4d624056735518"
OLD = "e419b4fcec609bac3e8564565c5960159a1adbe38fb44eb0f9ce6354373fcd6f"
FROZEN = "b3ee399134e2527fa168822ff798dea6f68027d6bc3c1787d568c6dc322dd0a7"
BATCHES = (SCHEMES[:6], SCHEMES[6:])


def verify(run):
    check(run)
    assert digest(run / "source/experiments/round13_plan.md") == PLAN
    assert digest(run.parent / "006/forward.json") == FROZEN
    assert digest(run.parent / "020/SHA256SUMS") == OLD
    assert all(
        digest(run / "inputs.json") == digest(run.parent / i / "inputs.json")
        for i in ("006", "020")
    )


def freeze(run):
    verify(run)
    snap(
        run,
        "experiments/round13.py",
        "strategies/round13.py",
        "strategies/round12.py",
        "strategies/round2.py",
        "experiments/round2.py",
        "validation/round1.py",
        "validation/test_round13.py",
        "validation/test_round12.py",
        "validation/test_round2.py",
        "experiments/round12.py",
        "validation/replay_round2.py",
    )
    for p in (run / "source").rglob("*.py"):
        old = run.parent / "020" / p.relative_to(run)
        if old.exists():
            assert digest(old) == digest(p)
    with (run / "design.json").open("x") as f:
        json.dump(
            dict(
                config=CONFIG,
                exits=EXITS,
                schemes=SCHEMES,
                weights=WEIGHTS,
                total_risk=0.01,
                total_capital=0.20,
                gap_N=0.5,
                selection="cap80_v1",
                reference=OLD,
                forward=FROZEN,
                plan=PLAN,
                inputs=digest(run / "inputs.json"),
                python=sys.version,
            ),
            f,
            indent=2,
        )
    (run / "books").mkdir()


def save_gz(run, key, table, data):
    path = run / "books" / f"{key}.{table}.csv.gz"
    with gzip.open(path, "xt", encoding="utf-8", newline="", compresslevel=4) as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)


def read_gz(run, key, table):
    with gzip.open(
        run / "books" / f"{key}.{table}.csv.gz", "rt", encoding="utf-8", newline=""
    ) as f:
        return list(csv.DictReader(f))


def main(run, rule, batch):
    verify(run)
    assert rule in EXITS and batch in (0, 1)
    cfg = parse_config(CONFIG)
    m = cfg.markets[0]
    assert (
        m.initial_cash == 10_000_000
        and m.execution.slippage_bps == m.execution.commission_bps == 5
    )
    h, schedule = load(run)
    events = group_actions(h)
    assert not h.dividends and not h.liquidations
    books = [Book(rule, g, cfg, h, events) for g in BATCHES[batch]]
    past = h.completed(55)
    for d in sorted(h.sessions):
        h.rebase(past, d)
        bars = {s: b[d] for s, b in h.daily.items() if d in b}
        for b in books:
            b.step(d, schedule.get(d), bars, past)
        for s, bar in bars.items():
            past[s].append(bar)
            del past[s][:-55]
    for b in books:
        b.finish()
        assert len(b.days) == 2417
        print(b.name, b.e, len(b.lots), "lots", len(b.a.ledger), "events", flush=True)
        for name, data in (
            ("orders", b.buys),
            ("lots", b.lots),
            ("daily", b.days),
            ("actions", [dict(case=b.name, **x) for x in b.a.ledger]),
        ):
            save_gz(run, b.name, name, data)


if __name__ == "__main__":
    run = Path(sys.argv[1])
    if len(sys.argv) == 2:
        freeze(run)
    else:
        main(run, sys.argv[2], int(sys.argv[3]))
