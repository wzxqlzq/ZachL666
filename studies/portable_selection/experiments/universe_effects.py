"""Isolate the ranking reference set, trading universe and post-selection deletion."""

import sys
import gzip
import csv
from pathlib import Path
import numpy as np
from .common import guard, seal, load, write, read
from .universe_lists import START
from .universe_review import LEDGER, MODES
from .universe_verify import TEST
from .universe_stats import evaluate, _paired
from .universe_quality import BOOK

TAPE = "9f1b3bf6a60e23aa0caec773c27cd6a303a7ef1cf648269514761b4254610490"
EXPLAIN = "6bc9acaccc557331d1eaf1d43501abb7c45bdf9ab919ca931cf20ff52a2355fc"


def check(root, storage, *, start=START, jobs=None):
    guard(root)
    extended = jobs is not None
    jobs = jobs or [("040", TEST), ("041", TAPE), ("042", EXPLAIN)]
    for i, h in [
        ("034", BOOK),
        ("036", LEDGER),
        *jobs,
    ]:
        assert seal(storage / i) == h
    src = storage / jobs[-1][0]
    levels = load(src / "meta.json")["days"]
    loc = levels.index(start)
    controls = (
        ["CSI", "F300", "all"]
        if extended
        else ["CSI", "bridge", "F300", "in_pool", "in_pick", "all"]
    )
    with np.load(src / "nav.npz") as bundle, np.load(storage / "036/nav.npz") as old:
        for a in controls:
            for m in MODES:
                for s in ("base", "delay"):
                    key = "CSI" if a == "bridge" else a
                    if extended:
                        key = "L_" + key
                    assert np.array_equal(
                        old[f"{s}__{key}__{m}"], bundle[f"{s}__{a}__{m}"]
                    )
        curves = {k: v[loc:] for k, v in bundle.items()}
    print(4 * len(controls), "control paths verified")
    plan = read(storage / jobs[0][0] / "choices.csv")
    if extended:
        assert seal(storage / "040") == TEST
        assert [r for r in plan if r["week"] >= START] == [
            r for r in read(storage / "040/choices.csv") if r["week"] >= START
        ]
        print("weekly candidates matched across starts")
    stats = evaluate(src, root / "checks", start=start)

    def obj(rows, a, m, **filters):
        (x,) = [
            x
            for x in rows
            if x["arm"] == a
            and x["case"] == m
            and all(x[k] == v for k, v in filters.items())
        ]
        return x

    rows = []
    for x in read(src / "accounts.csv"):
        if x["scenario"] != "base":
            continue
        a, m = x["arm"], x["case"]
        tag = "base__" + a + "__" + m
        weeks = [t for t in plan if t["universe"] == a and t["week"] >= start]
        with gzip.open(src / (tag + "_daily.csv.gz"), "rt", encoding="utf-8-sig") as f:
            days = list(csv.DictReader(f))[loc:]
        st = obj(stats["periods"], a, m, scenario="base", period="full")
        later = obj(stats["periods"], a, m, scenario="base", period="late")
        stress = obj(stats["periods"], a, m, scenario="delay", period="full")
        r = dict(
            **st,
            late=later["sharpe"],
            delay_sharpe=stress["sharpe"],
            delay_mdd=stress["mdd"],
            exposure=np.mean([float(t["mv"]) / float(t["nav"]) for t in days]),
            buys=x["buys"],
            gaps=x["gaps"],
            **{
                k: np.mean([int(t[k]) for t in weeks])
                for k in ["size", "slots", "overlap"]
            },
        )
        rows.append(r)
        print(
            a,
            m,
            *[
                round(r[k], 4)
                for k in ["cagr", "sharpe", "mdd", "exposure", "late", "delay_mdd"]
            ],
        )
    write(root / "comparison.csv", rows)
    out = []
    for a, b in [
        ("market_C", "all"),
        ("bridge", "market_C"),
        ("bridge", "all"),
        ("market_F", "all"),
        ("F300", "market_F"),
        ("F300", "all"),
        ("market_C", "market_F"),
        ("in_pool", "market_I"),
        ("csi_I", "float_I"),
        ("bridge", "post_all"),
        ("bridge", "post_csi"),
        ("in_pool", "F300"),
    ]:
        for m in MODES:
            v = _paired(
                curves["base__" + a + "__" + m], curves["base__" + b + "__" + m]
            )
            out.append(dict(arm=a, peer=b, case=m, **v))
            print(
                a,
                "minus",
                b,
                m,
                *[round(v[k], 3) for k in ["sharpe", "sharpe_lo", "sharpe_hi"]],
            )
    write(root / "effects.csv", out)


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))
