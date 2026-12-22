"""Numbered, isolated execution entry point for ZachL Roll Six."""

import argparse
import importlib.util
import json
from pathlib import Path
import sys
from importlib.metadata import version

from studies.manage import digest, verify
from .data import load


def get_args():
    p = argparse.ArgumentParser()
    p.add_argument("--market", required=True, choices=["CN"])
    for name in ("symbol", "start", "end", "warmup"):
        p.add_argument("--" + name, required=True)
    for name in ("root", "data", "db", "bars", "fine", "rules"):
        p.add_argument("--" + name, required=True, type=Path)
    p.add_argument("--capital", type=int, default=1_000_000)
    p.add_argument("--atr-n", type=int, default=14)
    p.add_argument(
        "--daily-atr", action="store_true", help="Use confirmed prior daily ATR"
    )
    p.add_argument("--atr-parameter", type=float, default=1)
    p.add_argument("--atr-offset", type=float, default=0)
    p.add_argument("--step", type=float, default=0.5)
    p.add_argument(
        "--zero-slip-commission",
        type=float,
        help="Run only touch vs one-fen penetration at this all-in commission rate, zero slippage",
    )
    p.add_argument("--check-data", action="store_true")
    return p.parse_args()


def prepare(a):
    base = Path("results/cn_rollsix").resolve()
    record = json.loads((a.root / "run.json").read_bytes())
    if (
        a.root.resolve().parent != base
        or a.root.is_symlink()
        or a.root.name != record["run"]
        or record["references"] != verify("cn_rollsix")
    ):
        raise ValueError("Run directory or reference version mismatch")
    for f in (a.rules, a.bars, a.fine):
        if not f.resolve().is_relative_to(base / "reference"):
            raise ValueError("Snapshot inputs before running")
    if not (
        a.warmup < a.start <= a.end
        and a.capital > 0
        and a.atr_n >= 1
        and a.atr_parameter > 0
        and 0 < a.step < 1
        and (a.zero_slip_commission is None or 0 < a.zero_slip_commission < 1)
    ):
        raise ValueError("Invalid configuration")
    dbhash = digest(a.db)
    with (a.root / "config.json").open("x") as f:
        json.dump(
            dict(
                settings=vars(a),
                argv=sys.argv,
                python=sys.version,
                packages={
                    k: version(k)
                    for k in ("vnpy", "duckdb", "polars", "numpy", "pandas")
                },
                sha256={
                    str(x): dbhash if x == a.db else digest(x)
                    for x in (
                        a.rules,
                        a.db,
                        a.data / "manifest.json",
                        a.bars,
                        a.fine,
                        Path("vnpy/alpha/strategy/backtesting.py"),
                        Path("vnpy/alpha/strategy/template.py"),
                        *sorted((a.root / "source").rglob("*.py")),
                    )
                },
            ),
            f,
            indent=2,
            default=str,
        )
    spec = importlib.util.spec_from_file_location("frozen_cn_rules", a.rules)
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    return rules, dbhash


if __name__ == "__main__":
    args = get_args()
    rules, dbhash = prepare(args)
    bars, sub, sessions = load(
        args, rules, dbhash, archive_close=args.bars.parent.name == "abc_decade_v1"
    )
    print("Data verified:", len(sessions), "sessions,", len(bars), "bars")
    if not args.check_data:
        from .report import replay

        replay(args, rules, bars, sub, sessions)
