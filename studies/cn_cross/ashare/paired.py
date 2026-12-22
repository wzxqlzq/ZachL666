"""The paired A-share entry point. Reject incomplete pairs and preserve 050 for replication."""

from pathlib import Path
from dataclasses import asdict
from argparse import ArgumentParser
from types import SimpleNamespace
from zipfile import ZipFile
from hashlib import sha256
from io import BytesIO
import sys
import json
import csv
import shutil
import gzip
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.ashare.book import CASES, Execution, AShareBook
from studies.cn_cross.ashare.replay import (
    KEYS,
    terms,
    policy,
    metrics,
    stats,
    tape,
    inputs,
    grid,
    REFS,
    audit,
    INITIAL,
    ROOT,
    CODE,
)
from studies.cn_cross.experiments.drawdown import write
from vnpy_research.reporting import write_json

ARCHIVE = "74831333997609727241a4b6f37eaa59929e8312ead267a9d888b628bcd1621d"
MECHANISMS = ("auction", "guard02")


def executions(market):
    if market != "CN":
        raise ValueError("Only Shanghai and Shenzhen A shares")
    pair = {k: CASES[k] for k in MECHANISMS}
    if tuple(pair.values()) != (Execution(), Execution(guard=2)):
        raise ValueError("execution assumptions changed")
    return pair


def validate_pairs(rows, keys=KEYS):
    pairs = {(x["strategy"], x["case"], x["variant"]) for x in rows}
    variants = {x["variant"] for x in rows}
    if (
        not rows
        or len(pairs) != len(rows)
        or pairs != {(k, m, v) for k in keys for m in MECHANISMS for v in variants}
    ):
        raise ValueError("each strategy and scenario requires both CN executions")
    return variants


def config():
    cli = ArgumentParser()
    cli.add_argument("--market", choices=["CN"], required=True)
    for key in ("root", "data", "db", "sources", "archive"):
        cli.add_argument("--" + key, type=Path, required=True)
    return cli.parse_args()


def prepare(args, multi=False):
    root = args.root
    executions(args.market)
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert digest(args.archive) == ARCHIVE
    with ZipFile(args.archive) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            h, name = line.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == h
        spec = json.loads(z.read("047/settings.json"))
        for name in ("book.py", "rules.py", "replay.py", "ledger.py"):
            assert digest(CODE / "ashare" / name) == spec["files"][name]
        for k in KEYS:
            assert spec["policies"][k] == policy(k)
    h, v, cal, sig, _ = inputs(root, args.data, grid())
    assert list(
        json.loads((root / "design.json").read_bytes())["config"]["markets"]
    ) == ["CN"]
    # Only expand coverage of the raw reference price lookup, never the signal pool.
    if multi:
        universe = set().union(*(pool for seq in v.pools.values() for pool in seq))
        scope = SimpleNamespace(
            pools={REFS["B"]: [universe]}, days=v.days, ix=v.ix, px=v.px
        )
    else:
        scope = v
    prices = terms(root, args.db, args.sources, args.data, scope)
    snap = root / "source/ashare"
    snap.mkdir()
    for src in sorted((CODE / "ashare").iterdir()):
        if src.suffix not in (".py", ".md"):
            continue
        if not multi and ("_check" in src.name or src.name.startswith("neighbours")):
            continue
        shutil.copyfile(src, snap / src.name)
    write_json(
        root / "paired_settings.json",
        dict(
            argv=sys.argv,
            market=args.market,
            archive=ARCHIVE,
            engines={m: asdict(e) for m, e in executions(args.market).items()},
            policies={k: policy(k) for k in KEYS},
            source={x.name: digest(x) for x in snap.iterdir()},
        ),
    )
    return h, v, cal, sig, prices


def compare_old(archive, key, mech, b):
    prefix = f"047/{key}__{mech}"
    with ZipFile(archive) as z:
        with np.load(BytesIO(z.read("047/curves.npz"))) as nv:
            assert np.array_equal([x["nav"] for x in b.daily], nv[key + "__" + mech])
        for tag, rows in [("orders", b.orders), ("daily", b.daily)]:
            import io

            original = csv.DictReader(
                io.StringIO(
                    gzip.decompress(z.read(prefix + "_" + tag + ".csv.gz")).decode(
                        "utf-8-sig"
                    )
                )
            )
            for old, now in zip(original, rows, strict=True):
                actual = {
                    n: (json.dumps(x, sort_keys=True) if n == "holdings" else str(x))
                    for n, x in now.items()
                }
                assert old == actual, (tag, key, mech, now["day"])
    return dict(
        strategy=key,
        case=mech,
        nav=len(b.daily),
        daily=len(b.daily),
        orders=len(b.orders),
    )


class Recorder:
    def __init__(self, root):
        self.root = root
        self.scores = []
        self.checks = []
        self.trading = []
        self.paths = {}

    def add(self, b, k, m, variant, year=2017, reconcile=audit):
        days = b.v.days[120:]
        start = next(i for i, d in enumerate(days) if d >= str(year))
        nav = np.array([x["nav"] for x in b.daily])
        assert (nav[: start + 1] == INITIAL).all()
        assert all(
            x["day"] >= days[start] and x["signal"] >= days[start] for x in b.orders
        )
        self.checks.append(
            dict(
                strategy=k, case=m, variant=variant, **reconcile(b.v, b.daily, b.orders)
            )
        )
        self.trading.append(dict(variant=variant, **stats(k, m, b)))
        score = dict(
            variant=variant,
            start=days[start],
            **metrics(k, m, nav[start:], days[start:]),
        )
        score["eligible"] = int(score["drawdown"] >= -0.3 - 1e-12)
        self.scores.append(score)
        name = "__".join([k, m, variant])
        self.paths[name] = nav
        tape(self.root / (name + "_orders.csv.gz"), b.orders)
        tape(
            self.root / (name + "_daily.csv.gz"),
            [
                dict(x, holdings=json.dumps(x["holdings"], sort_keys=True))
                for x in b.daily
            ],
        )
        print(name, round(score["sharpe"], 5), round(score["drawdown"], 5), flush=True)

    def save(self, required_variants):
        for name, rows in [
            ("scores", self.scores),
            ("checks", self.checks),
            ("execution", self.trading),
        ]:
            assert validate_pairs(rows) == set(required_variants)
            write(self.root / (name + ".csv"), rows)
        with (self.root / "curves.npz").open("xb") as f:
            np.savez_compressed(f, **self.paths)
        print(
            "verified",
            len(self.checks),
            sum(r["days"] for r in self.checks),
            max(r["max_error"] for r in self.checks),
        )


def run(args):
    h, v, cal, signal, prices = prepare(args)
    sink = Recorder(args.root)
    checks = []
    for year in [2017, 2022, 2025]:
        pool = [
            w if d >= str(year) else frozenset()
            for w, d in zip(v.pools[REFS["B"]], v.days, strict=True)
        ]
        for k in KEYS:
            for m, engine in executions(args.market).items():
                b = AShareBook(h, v, policy(k), pool, signal, prices, engine).run(cal)
                if year == 2017:
                    checks.append(compare_old(args.archive, k, m, b))
                sink.add(b, k, m, "main" if year == 2017 else "cash" + str(year), year)
    write(args.root / "reproduced.csv", checks)
    write_json(args.root / "days.json", v.days[120:])
    sink.save(["main", "cash2022", "cash2025"])


if __name__ == "__main__":
    run(config())
