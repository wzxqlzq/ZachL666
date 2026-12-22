"""Single preregistered change to weekly selection. No outcomes in ranking."""

import csv
import gc
import json
import math
from datetime import date
from itertools import groupby
import numpy as np
from settings import OUT, ROOT, SRC, context, digest, specs, write
from returns import load, aligned
from correlation import cross, first
from credit import bound, FullFill, FullRights
from vnpy_research.breadth import project
from vnpy_research.engine import replay_steps
from vnpy_research.random_control import lockstep
from vnpy_research.analytics import summarize
from vnpy_research.reporting import export_market, write_csv


def contraction(x):
    assert x.shape == (30, 50)
    downside = np.minimum(x, 0.0) ** 2
    before = np.sqrt(downside[:, :40].mean(axis=1))
    recent = np.sqrt(downside[:, 40:].mean(axis=1))
    ratio = np.divide(recent, before, where=(before > 0), out=np.full(30, np.nan))
    valid = np.isfinite(ratio)
    n = int(valid.sum())
    z = np.full(30, 0.5)
    if n > 1:
        _, inv, cnt = np.unique(ratio[valid], return_inverse=True, return_counts=True)
        z[valid] = (np.cumsum(cnt) - 0.5 * (cnt - 1) - 1)[inv] / (n - 1)
    return ratio, z, max(n - 1, 1)


def make_schedules():
    ix, days, r = aligned()
    plans = {k: {} for k in specs}
    neutral = 0
    with (
        (SRC / "base_candidates.csv").open(encoding="utf-8-sig") as fp,
        (OUT / "scores.csv").open("x", encoding="utf-8-sig", newline="") as log,
    ):
        w = csv.writer(log)
        w.writerow(["week", "symbol", "ratio", "cost_add", "selected"])
        for week, block in groupby(csv.DictReader(fp), key=lambda q: q["week"]):
            t = days[week]
            items = list(block)
            assert [int(q["w4_rank"]) for q in items] == list(range(1, 31))
            assert all(days[q["asof"]] == t - 1 for q in items) and t >= 60
            syms = [q["symbol"] for q in items]
            p = r[[ix[s] for s in syms], t - 60 : t]
            corr = cross(p, p)
            ratio, z, denom = contraction(p[:, -50:])
            neutral += int(np.isnan(ratio).sum())
            raw = (np.array([float(q["base_cost"]) for q in items]) - 1) * 29
            base = np.rint(raw)
            assert np.allclose(raw, base, atol=1e-10, rtol=0)
            confirm = np.array(
                [
                    float(q["prior60"]) < 0 < float(q["recent20"])
                    and int(q["wins20"]) >= 3
                    for q in items
                ]
            )
            # Preserve exact ties by computing on a common integral scale.
            costs = {
                "R4_long": base,
                "TW8": base - 8 * 29 * confirm,
                "DS4": base * denom + np.rint(4 * 29 * denom * z),
            }
            for k in plans:
                chosen = first(costs[k], corr)
                plans[k][date.fromisoformat(week)] = tuple(syms[i] for i in chosen)
            for i, sym in enumerate(syms):
                w.writerow(
                    [
                        week,
                        sym,
                        ratio[i] if np.isfinite(ratio[i]) else "",
                        4 * z[i],
                        int(sym in plans["DS4"][date.fromisoformat(week)]),
                    ]
                )
    assert all(len(t) == 510 for t in plans.values())
    print("Weekly scores ready. Neutral due to missing or zero denominator:", neutral)
    return plans


def run():
    manifest = json.loads((SRC / "sha006.json").read_text())
    inputs = {
        str(p.relative_to(ROOT)): digest(p)
        for p in [ROOT / "plan.json", *sorted(SRC.glob("*"))]
        if p.is_file()
    }
    assert (
        inputs["plan.json"]
        == (ROOT / "registered.txt").read_text().splitlines()[1].split()[0]
    )
    (OUT / "inputs.json").write_text(json.dumps(inputs, indent=2))
    load()
    assert digest(OUT / "aligned.npz") == manifest["output/aligned.npz"]
    ranks = make_schedules()
    gc.collect()
    m, cfg, h, cal = context()
    print("PIT, Turtle, weekly control and input hashes checked")
    books = {k: project(cal, d, 10) for k, d in ranks.items()}
    (OUT / "schedules").mkdir()
    for k, book in books.items():
        assert len(book) == 510 and all(
            v.as_of < d
            and len(set(v.symbols)) == 10
            and set(v.symbols) <= set(m.eligible(d))
            for d, v in book.items()
        )
        name = f"schedules/{k}.csv"
        write_csv(
            OUT / name,
            [
                dict(
                    effective=v.effective,
                    as_of=v.as_of,
                    count=10,
                    symbols=",".join(v.symbols),
                )
                for v in book.values()
            ],
        )
        if k != "DS4":
            assert digest(OUT / name) == manifest["output/" + name]
    full = bound(
        lockstep,
        replay_steps=bound(replay_steps, Simulator=FullFill, Entitlements=FullRights),
    )
    checks = 0
    results = []
    for f, engine in [("finite", lockstep), ("unlimited", full)]:
        (OUT / f).mkdir()
        for k, res in zip(books, engine(m, cfg, h, list(books.values())), strict=True):
            summary = summarize(res)
            assert all(q["equity"] > 0 for q in res.account.curve)
            assert all(
                math.isclose(s.risk, 0.01 * s.equity)
                for s in res.signals
                if s.side == "BUY"
            )
            if f == "unlimited":
                assert not any(
                    o.reason in ("cash_limited", "insufficient_cash", "risk_below_lot")
                    for o in res.orders
                )
                assert all(
                    o.filled == o.requested
                    for o in res.orders
                    if o.side == "BUY" and o.status == "FILLED"
                )
            path = OUT / f / k
            export_market(path, res, summary)
            if k != "DS4":
                for p in path.glob("*.csv"):
                    assert digest(p) == manifest[str(p.relative_to(ROOT))], p
                    checks += 1
            results.append(dict(key=k, fund=f, **summary))
            print(k, f, summary["closed"], summary["sharpe"])
        gc.collect()
    assert checks == 20
    write("runs.csv", results)
    print("Six accounts reconciled. Both 006 schedules and 20 ledgers match.")


if __name__ == "__main__":
    run()
