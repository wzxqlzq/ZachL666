"""Short batches using the frozen 021 price matrix as a read-only input."""

import sys
import json
from pathlib import Path
from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import snap, check, load
from studies.cn_trade.experiments.round1 import CONFIG, DATA
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.experiments.round13 import FROZEN, save_gz, read_gz
from studies.cn_trade.strategies.round14 import (
    Book,
    BASE,
    SCHEMES,
    EXITS,
    DIAGNOSTICS,
    terms,
)
from vnpy_research.config import parse_config

PLAN = "f37e7c5cf4cdb0323e6c1b2f7b3cf21ee89639cddc0e6ae42cfdd0cd4988b229"
REF = "c6a3a43af28197729483ccdb647a9cba4f7cba4ca94ea5efc036420dd00dd549"
INPUTS = "27cd40388f2eadd3134a975f2a45efbb379998523cd2f48dc932646a8f392efd"
BATCHES = (
    (BASE, "G111111", "G111100", "G111110", "LB"),
    ("G011101", "G101101", "G110101", "G111001", "G000000", "G101110"),
    tuple(DIAGNOSTICS),
)


def verify(run):
    check(run)
    old = run.parent / "021"
    assert digest(run / "source/experiments/round14_plan.md") == PLAN
    assert digest(old / "SHA256SUMS") == REF and digest(old / "inputs.json") == INPUTS
    assert digest(run.parent / "006/forward.json") == FROZEN
    assert (
        digest(DATA / "manifest.json")
        == json.loads((old / "inputs.json").read_bytes())["pit"]
    )
    assert sorted(x for b in BATCHES for x in b) == sorted([*SCHEMES, *DIAGNOSTICS])
    return old


def freeze(run):
    old = verify(run)
    assert (
        digest(old / "cache/daily.npy")
        == json.loads((old / "inputs.json").read_bytes())["cached"]
    )
    with (run / "inputs.json").open("xb") as f:
        f.write((old / "inputs.json").read_bytes())
    snap(
        run,
        "experiments/round14.py",
        "strategies/round14.py",
        "validation/test_round14.py",
        "experiments/round13.py",
        "strategies/round13.py",
        "strategies/round12.py",
        "strategies/round2.py",
        "experiments/prepare_round2.py",
        "experiments/round1.py",
        "experiments/round2.py",
        "strategies/round1.py",
        "validation/round1.py",
        "validation/test_round12.py",
        "experiments/round12.py",
    )
    for p in (run / "source").rglob("*.py"):
        if "round14" not in p.name:
            assert digest(p) == digest(old / p.relative_to(run))
    with (run / "design.json").open("x") as f:
        json.dump(
            dict(
                reference=REF,
                plan=PLAN,
                inputs=INPUTS,
                price_path="021/cache/daily.npy",
                forward=FROZEN,
                selection="cap80_v1",
                inherited_config=CONFIG,
                exits=EXITS,
                overrides={k: terms(k) for k in SCHEMES},
                fields=["c1", "c2", "r1", "r2", "k1", "k2"],
                diagnostics_fixed_denominators_2N=DIAGNOSTICS,
                split=True,
                gap_N=0.5,
                python=sys.version,
            ),
            f,
            indent=2,
        )
    (run / "books").mkdir()


def main(run, rule, batch):
    old = verify(run)
    assert rule in EXITS and batch in range(len(BATCHES))
    cfg = parse_config(CONFIG)
    m = cfg.markets[0]
    assert (
        m.initial_cash == 10_000_000
        and m.execution.slippage_bps == m.execution.commission_bps == 5
    )
    h, schedule = load(old)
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
        for name, data in (
            ("orders", b.buys),
            ("lots", b.lots),
            ("daily", b.days),
            ("actions", [dict(case=b.name, **x) for x in b.a.ledger]),
        ):
            save_gz(run, b.name, name, data)
            if b.group == "LB":
                curr = read_gz(run, b.name, name)
                for x, y in zip(curr, read_gz(old, b.name, name), strict=True):
                    assert all(x[k] == v for k, v in y.items()), (name, x, y)
        print(b.name, b.e, len(b.lots), "buys", len(b.a.ledger), "events", flush=True)
        if b.group == "LB":
            print(rule, "021 matched all 2417 daily balances, orders, lots and actions")


if __name__ == "__main__":
    run = Path(sys.argv[1])
    if len(sys.argv) == 2:
        freeze(run)
    else:
        main(run, sys.argv[2], int(sys.argv[3]))
