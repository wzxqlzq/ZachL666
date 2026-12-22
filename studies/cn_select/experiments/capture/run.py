"""Reproduce six frozen portfolios and an independent, issuer-level event ledger."""

import json
from dataclasses import replace, asdict
from datetime import date
from collections import Counter
from itertools import groupby
from settings import OUT, ROOT, SRC, specs, read, digest, context
from credit import FullFill, FullRights, bound
from vnpy_research.strategies import Turtle
from vnpy_research.random_control import lockstep
from vnpy_research.engine import replay_steps
from vnpy_research.breadth import project
from vnpy_research.analytics import summarize
from vnpy_research.reporting import export_market, write_csv


class Episodes(Turtle):
    """A separate starting budget per eligible trade; no performance or sizing signal fed to the main portfolios."""

    def __init__(self, cfg, capital):
        super().__init__(cfg)
        self.capital = capital

    def on_bar(self, c):
        return super().on_bar(replace(c, equity=self.capital))


def run():
    manifest = {
        p: h
        for h, p in (
            s.split(maxsplit=1) for s in (SRC / "008.sha256").read_text().splitlines()
        )
    }
    assert (
        digest(ROOT / "plan.json")
        == (ROOT / "registered.txt").read_text().splitlines()[1].split()[0]
    )
    hashes = {
        str(p.relative_to(ROOT)): digest(p)
        for p in [ROOT / "plan.json", *sorted(SRC.rglob("*"))]
        if p.is_file()
    }
    (OUT / "inputs.json").write_text(json.dumps(hashes, indent=2))
    m, cfg, h, cal = context()
    print("Market history, rules, PIT universe and frozen CN_10 path digests verified")
    pool = {}
    for w, block in groupby(read(SRC / "base_candidates.csv"), key=lambda q: q["week"]):
        rows = list(block)
        assert [int(q["w4_rank"]) for q in rows] == list(range(1, 31))
        assert len({q["asof"] for q in rows}) == 1 and rows[0]["asof"] < w
        pool[date.fromisoformat(w)] = tuple(q["symbol"] for q in rows)
    base = project(cal, pool, 30)
    assert len(base) == 510 and all(
        len(set(q.symbols)) == 30 and set(q.symbols) <= set(m.eligible(d))
        for d, q in base.items()
    )
    books = {}
    for f in ["finite", "unlimited"]:
        for k in specs:
            p = SRC / "schedules" / (k + ".csv")
            assert manifest["output/schedules/" + p.name] == digest(p)
            ranks = {
                date.fromisoformat(q["effective"]): tuple(q["symbols"].split(","))
                for q in read(p)
            }
            table = project(cal, ranks, 10)
            assert set(table) == set(base) and all(
                len(set(q.symbols)) == 10 and set(q.symbols) <= set(pool[d])
                for d, q in table.items()
            )
            books[f, k] = table
    books["pool", "W4"] = base
    kind = {id(v): a[0] for a, v in books.items()}
    full = bound(replay_steps, Simulator=FullFill, Entitlements=FullRights)

    def route(market, cfg, hist, strategy, schedule, shared, bars):
        f = kind[id(schedule)]
        method = replay_steps if f == "finite" else full
        if f == "pool":
            strategy = Episodes(cfg, market.initial_cash)
        return method(market, cfg, hist, strategy, schedule, shared, bars)

    driver = bound(lockstep, replay_steps=route)
    for f in ("finite", "unlimited"):
        (OUT / f).mkdir()
    compares = 0
    for (fund, key), res in zip(
        books, driver(m, cfg, h, list(books.values())), strict=True
    ):
        path = OUT / fund / key
        if fund != "pool":
            summary = summarize(res)
            export_market(path, res, summary)
            for p in path.glob("*.csv"):
                assert digest(p) == manifest[str(p.relative_to(ROOT))], p
                compares += 1
            print(fund, key, summary["closed"], round(summary["sharpe"], 4))
        else:
            path.mkdir(parents=True)
            write_csv(path / "trades.csv", res.account.trades)
            write_csv(path / "signals.csv", [asdict(q) for q in res.signals])
            write_csv(path / "orders.csv", [asdict(q) for q in res.orders])
            if res.account.ledger:
                write_csv(path / "entitlements.csv", res.account.ledger)
            counter = Counter(
                (o.status, o.reason) for o in res.orders if o.side == "BUY"
            )
            assert not any(
                o.reason in ("cash_limited", "insufficient_cash") for o in res.orders
            )
            assert all(s.risk == 100000.0 for s in res.signals if s.side == "BUY")
            print("W4 reference:", len(res.account.trades), counter)
    assert compares == 30
    print("Verified 30 individual archived strategy ledgers")


if __name__ == "__main__":
    run()
