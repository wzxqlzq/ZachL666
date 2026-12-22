"""Rebuild point-in-time weekly schedules and replay the unchanged Turtle."""

from collections import defaultdict
from itertools import islice
import gc
import math
import json
from settings import ROOT, OUT, SRC, specs, context, write, digest
from returns import load, aligned
from picker import build, schedules
from credit import bound, FullFill, FullRights
from vnpy_research.breadth import project
from vnpy_research.engine import replay_steps
from vnpy_research.random_control import lockstep
from vnpy_research.analytics import summarize
from vnpy_research.reporting import export_market, write_csv

funds = ("finite", "unlimited")
diagnostic = bound(
    lockstep,
    replay_steps=bound(replay_steps, Simulator=FullFill, Entitlements=FullRights),
)
winners = []
results = []
checks = []


def play(ctx, jobs, ranks, main):
    m, cfg, h, cal = ctx
    for key, seq in ranks.items():
        book = project(cal, seq, 10)
        assert len(book) == 510 and all(
            a.as_of < d
            and len(set(a.symbols)) == 10
            and set(a.symbols) <= set(m.eligible(d))
            for d, a in book.items()
        )
        omitted = set(jobs[key][1].split(","))
        assert all(not omitted.intersection(v.symbols) for v in book.values())
        csvfile = OUT / "schedules" / (key + ".csv")
        write_csv(
            csvfile,
            [
                dict(
                    effective=v.effective,
                    as_of=v.as_of,
                    count=len(v.symbols),
                    symbols=",".join(v.symbols),
                )
                for v in book.values()
            ],
        )
        if main and key != "TW8":
            assert csvfile.read_bytes() == (SRC / key / "selections.csv").read_bytes()
            if key == "R4_long":
                assert csvfile.read_bytes() == (SRC / "selections.csv").read_bytes()
    for fund, sim in zip(funds, (lockstep, diagnostic), strict=True):
        it = iter(ranks)
        while batch := list(islice(it, 8)):
            chosen = [project(cal, ranks[k], 10) for k in batch]
            for name, res in zip(batch, sim(m, cfg, h, chosen), strict=True):
                key = name.split("__")[0]
                excluded = jobs[name][1]
                total = summarize(res)
                assert all(q["equity"] > 0 for q in res.account.curve)
                assert all(
                    math.isclose(s.risk, 0.01 * s.equity)
                    for s in res.signals
                    if s.side == "BUY"
                )
                if fund == "unlimited":
                    assert not any(
                        o.reason
                        in ("insufficient_cash", "cash_limited", "risk_below_lot")
                        for o in res.orders
                    )
                    assert all(
                        o.filled == o.requested
                        for o in res.orders
                        if o.side == "BUY" and o.status == "FILLED"
                    )
                p = OUT / fund / name
                export_market(p, res, total)
                if main and key != "TW8":
                    for f in sorted(p.glob("*.csv")):
                        assert (
                            f.read_bytes() == (SRC / key / fund / f.name).read_bytes()
                        ), f
                        if key == "R4_long" and fund == "finite":
                            assert f.read_bytes() == (SRC / f.name).read_bytes(), f
                        checks.append(
                            dict(fund=fund, key=key, file=f.name, sha256=digest(f))
                        )
                if main:
                    for per, start in [("full", 2017), ("2022+", 2022)]:
                        profit = defaultdict(float)
                        for q in res.account.trades:
                            if q["entry_time"].year >= start:
                                profit[q["symbol"]] += q["net_pnl"]
                        symbol = max(profit, key=profit.get)
                        winners.append(
                            dict(
                                key=key,
                                fund=fund,
                                period=per,
                                symbol=symbol,
                                pnl=profit[symbol],
                            )
                        )
                results.append(
                    dict(key=key, fund=fund, job=name, omit=excluded, **total)
                )
                print(
                    fund, name, total["closed"], round(total["sharpe"], 4), flush=True
                )
            gc.collect()


def run():
    hashes = {
        str(f.relative_to(ROOT)): digest(f)
        for f in [ROOT / "plan.json", *sorted(SRC.rglob("*"))]
        if f.is_file()
    }
    (OUT / "inputs.json").write_text(json.dumps(hashes, indent=2))
    for p in ["schedules", *funds]:
        (OUT / p).mkdir()
    load()
    rets = aligned()
    ctx = context()
    print(
        "Verified PIT and weekly CN_10, compacted lossless market history", flush=True
    )
    panels = build(ctx)
    print("510 weekly panels, all prior closing histories verified", flush=True)
    jobs = {k: (v, "") for k, v in specs.items()}
    ranks, _ = schedules(panels, rets, jobs, "base")
    play(ctx, jobs, ranks, True)
    assert len(checks) == 30
    write("ledger_check.csv", checks)
    write("winners.csv", winners)
    salt = "000792.SZSE"
    scenarios = sorted(
        {
            salt,
            *(r["symbol"] for r in winners),
            *(
                ",".join(sorted({salt, r["symbol"]}))
                for r in winners
                if r["key"] == "TW8"
            ),
        }
    )
    print("Common stress sets", scenarios, flush=True)
    jobs = {
        k + "__" + s.replace(",", "_"): (v, s)
        for s in scenarios
        for k, v in specs.items()
    }
    ranks, _ = schedules(panels, rets, jobs, "stress")
    play(ctx, jobs, ranks, False)
    write("runs.csv", results)
    print(
        "Verified all three prior schedules and 30 ledgers. Accounts",
        len(results),
        flush=True,
    )


if __name__ == "__main__":
    run()
