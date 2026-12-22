"""Reconstruct rankings independently and replay every saved order and cash movement."""

import sys, json, shutil, statistics
from types import SimpleNamespace as NS
from collections import defaultdict, deque
from pathlib import Path
from ..experiments.ndx_split import load, GRID, AXES, sha
from ..experiments.report import table
from ..experiments.market import rows, save
from .ndx_audit import audit, check


def check_grid(out, lock):
    data = table(out / "training_grid.csv")
    assert sha(out / "training_grid.csv") == lock["grid"]
    assert len(data) == 144
    lookup = {}
    for r in data:
        x = tuple(float(r[k]) for k in AXES)
        lookup[x] = r
        check(
            r["raw_score"],
            (float(r["sharpe"]) + min(float(r["sharpe1"]), float(r["sharpe2"]))) / 2,
        )
        ok = (
            min(int(r["closed1"]), int(r["closed2"])) >= 30
            and min(float(r["first"]), float(r["second"])) > 0
        )
        assert str(ok) == r["eligible"]
    assert set(lookup) == set(GRID)
    for x, r in lookup.items():
        neighbors = []
        for y, other in lookup.items():
            distances = [
                abs(axis.index(a) - axis.index(b))
                for a, b, axis in zip(x, y, AXES.values())
            ]
            if sum(distances) == 1:
                neighbors.append(float(other["raw_score"]))
        check(r["score"], (float(r["raw_score"]) + statistics.median(neighbors)) / 2)
    assert (
        sorted(
            data,
            key=lambda r: (
                r["eligible"] != "True",
                -float(r["score"]),
                -float(r["mdd"]),
                r["code"],
            ),
        )
        == data
    )
    for k in lock["rule"]:
        check(lock["rule"][k], data[0][k])


def main():
    root, old, out = map(Path, sys.argv[1:])
    meta = json.loads((out / "parameters.json").read_text())
    lock = json.loads((out / "locked.json").read_text())
    assert meta["scenarios"]["selected"] == lock["rule"]
    if meta["train"]:
        check_grid(out, lock)
    else:
        assert meta["start"] > lock["end"]
        assert meta["scenarios"]["stress"] == dict(lock["rule"], slip=10)
    h, pools = load(root, old, meta["train"])
    days = sorted(set(h.sessions).union(*(v.rows.keys() for v in h.daily.values())))
    fac = defaultdict(lambda: 1.0)
    seq = defaultdict(lambda: deque(maxlen=121))
    ended = set()
    leaders = defaultdict(dict)
    for r in table(out / "ranks.csv"):
        leaders[int(r["mom"])][r["date"]] = {
            f"s{j + 1}": r[k]
            for j, k in enumerate(("first", "second", "third", "fourth"))
        }
    for d in days:
        ended.update(h.terminals.get(d, ()))
        for a in h.actions.get(d, ()):
            fac[a.symbol] *= a.multiplier
        if d in h.sessions:
            for n, saved in leaders.items():
                m = {
                    s: seq[s][-1] / seq[s][-1 - n] - 1
                    for s in pools[d] - ended
                    if len(seq[s]) >= max(n + 1, 89)
                }
                order = sorted(m, key=lambda s: (-m[s], s))[:4]
                actual = list(saved[str(d)].values())
                if order != actual:
                    assert len(set(actual)) == 4
                    for u, v in zip(order, actual):
                        check(m[u], m[v])
        for s, ds in h.daily.items():
            if d in ds.rows:
                seq[s].append(ds.rows[d][3] / fac[s])
    res = []
    summary = {r["strategy"]: r for r in table(out / "summary.csv")}
    for key, cfg in meta["scenarios"].items():
        row = audit(
            h,
            NS(eligible=pools.__getitem__),
            leaders[cfg["mom"]],
            out / key,
            cfg,
            summary[key],
        )
        if cfg["max_layers"] == 1:
            assert int(summary[key]["adds"]) == 0
        trades = table(out / key / "trades.csv")
        assert max(int(t["layers"]) for t in trades) <= cfg["max_layers"]
        res.append(row)
    ix = table(out / "ndx.csv")
    assert len(ix) == len(h.sessions)
    for x, d in zip(ix, sorted(h.sessions)):
        assert str(d) == x["date"]
        check(x["equity"], 60000 * h.index[d].close / h.index[min(h.sessions)].open)
    rows(out / "ledger_check.csv", res)
    status = dict(
        verified_fills=sum(x["fills"] for x in res),
        days=len(ix),
        ranks=len(leaders) * len(ix),
        max_error=max(x["equity_max_error"] for x in res),
        lock_sha=sha(out / "locked.json"),
    )
    save(out / "checks.json", status)
    shutil.copyfile(Path(__file__), out / "audit_source.py")
    print(status)


if __name__ == "__main__":
    main()
