"""Six finite cash accounts on the same historical calendar."""

from pathlib import Path
import json
import sys
from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import check, snap, load
from studies.cn_trade.experiments.round1 import CONFIG
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round12 import Book, EXITS, GROUPS
from studies.cn_trade.validation.round1 import rows, save
from vnpy_research.config import parse_config

PLAN = "460274ace08a4217f08bd9ababb7365bf1b056bdde98b8717e44cd25031ed231"
OLD = "0c47f8ec3b2607b9254722f95aadbd13634b05e2588a283b4089ab14baf4de83"
FROZEN = "b3ee399134e2527fa168822ff798dea6f68027d6bc3c1787d568c6dc322dd0a7"


def verify(run):
    check(run)
    assert digest(run / "source/experiments/round12_plan.md") == PLAN
    assert digest(run.parent / "006/forward.json") == FROZEN
    assert digest(run.parent / "018/SHA256SUMS") == OLD
    assert json.loads((run.parent / "018/design.json").read_bytes())["config"] == CONFIG
    assert all(
        digest(run / "inputs.json") == digest(run.parent / i / "inputs.json")
        for i in ("006", "018")
    )


def compare(run, book, old_fills):
    old = run.parent / "018/accounts" / book.name
    for r, y in zip(book.days, rows(old / "equity_curve.csv"), strict=True):
        assert str(r["date"]) == y["time"][:10]
        for k in ("cash", "equity", "positions", "receivable", "market_value"):
            assert abs(r[k] - float(y[k])) < 0.0001, (
                book.name,
                k,
                r["date"],
                r[k],
                y[k],
            )
    for r, y in zip(
        [x for x in book.buys if x["layer"] > 1 and x["shares"]],
        [x for x in old_fills if x["case"] == book.name],
        strict=True,
    ):
        for k in ("symbol", "date", "entry", "signal", "shares", "layer"):
            assert str(r[k]) == y[k], (k, r, y)
        for k in ("price", "N", "commission", "stop_after"):
            assert abs(r[k] - float(y[k])) < 0.00001
    print(book.name, "018 daily and fills match", len(book.days), flush=True)


def settings():
    return {**CONFIG, "strategy": {**CONFIG["strategy"], "risk_per_trade": 0.005}}


def main(run):
    if not (run / "source/experiments/round12_plan.md").exists():
        snap(run, "experiments/round12_plan.md")
    verify(run)
    snap(
        run,
        "experiments/round12.py",
        "strategies/round12.py",
        "strategies/round2.py",
        "experiments/round2.py",
        "validation/round1.py",
    )
    cfg = parse_config(settings())
    m = cfg.markets[0]
    assert (
        m.initial_cash == 10_000_000
        and m.execution.slippage_bps == m.execution.commission_bps == 5
    )
    with (run / "design.json").open("x") as f:
        json.dump(
            dict(
                config=settings(),
                exits=EXITS,
                groups=GROUPS,
                capital_limits=dict(C=None, Dual=0.05, Layer=0.05),
                unit_risk=0.005,
                layer_limit=4,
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
    h, schedule = load(run)
    events = group_actions(h)
    assert not h.dividends and not h.liquidations
    books = [Book(k, g, cfg, h, events) for k in EXITS for g in GROUPS]
    past = h.completed(55)
    for i, d in enumerate(sorted(h.sessions), 1):
        h.rebase(past, d)
        bars = {s: b[d] for s, b in h.daily.items() if d in b}
        for b in books:
            b.step(d, schedule.get(d), bars, past)
        for s, bar in bars.items():
            past[s].append(bar)
            del past[s][:-55]
        if i % 600 == 0:
            print(i, d, flush=True)
    old = rows(run.parent / "018/add_fills.csv")
    for b in books:
        b.finish()
        if b.group == "C":
            compare(run, b, old)
        print(b.name, b.e, len(b.lots), "lots", len(b.a.ledger), "events", flush=True)
    signals = [x for b in books for x in b.buys]
    save(run / "buy_orders.csv", signals)
    save(
        run / "add_fills.csv",
        sorted(
            [x for x in signals if x["layer"] > 1 and x["shares"]],
            key=lambda r: (r["case"], r["date"], r["symbol"]),
        ),
    )
    save(run / "lots.csv", [x for b in books for x in b.lots])
    save(
        run / "actions.csv", [dict(case=b.name, **x) for b in books for x in b.a.ledger]
    )
    save(run / "daily.csv", [x for b in books for x in b.days])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
