"""Replay the locked date panels without reusing balances or tuning per period."""

import gc
import json
from copy import copy
from dataclasses import asdict
from itertools import product
from vnpy.alpha import AlphaLab
from studies.manage import digest
from .run import get_args, prepare
from .data import load
from .report import METHODS, next_open, write, summary
from .decade_replay import PANELS, DATA_HASH, seeds, rank, paired, root_hash
from ..validation.audit import audit, check
from ..strategies.phase import POLICIES, PhaseEngine

PERIODS = {
    "all": PANELS["all"],
    "pre": ("2017-01-01", "2017-01-03", "2022-12-31"),
    "post": ("2022-10-01", "2023-01-01", "2026-12-16"),
    "post24": ("2023-10-01", "2024-01-01", "2026-12-16"),
    "old": PANELS["old"],
    "mid": ("2019-10-01", "2020-01-01", "2022-12-31"),
    "recent": PANELS["recent"],
    "new": PANELS["new"],
    "early": PANELS["early"],
}
CASES = ("through", "fine", "touch")


def frozen(a):
    pins = json.loads((a.root / "source" / "decade_pins.json").read_bytes())
    manifests = {}
    for group in ("prospective", "screen", "blend"):
        n, h = pins[group]
        path = a.root.parent / n / "SHA256SUMS"
        check(digest(path) == h, group)
        manifests[group] = {
            file: sig
            for sig, file in (
                line.split("  ", 1) for line in path.read_text().splitlines()
            )
        }
    return manifests


def regression(k, w, scenario):
    if k == "blend" and w == "all":
        return "blend"
    if k in ("hold", "shallow"):
        if w in ("all", "old", "new"):
            return "prospective"
        if w in ("early", "recent") and scenario != "touch":
            return "screen"
    return ""


def replay(a):
    rules, dbhash = prepare(a)
    check(
        (a.symbol, a.market, a.capital, a.atr_n, a.daily_atr, a.zero_slip_commission)
        == ("601288.SSE", "CN", 1000000, 14, False, 0.000084),
        "settings",
    )
    check(a.bars.parent.name == "abc_decade_v1", "version")
    bars, sub, days = load(a, rules, dbhash, archive_close=True)
    check(digest(a.root / "quality.csv") == DATA_HASH, "coverage")
    prior = seeds(a)
    past = frozen(a)
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    with (a.root / "plan.json").open("x") as f:
        json.dump(
            dict(
                panels=PERIODS,
                cases=CASES,
                settings={k: asdict(p) for k, p in POLICIES.items()},
            ),
            f,
            indent=2,
            ensure_ascii=False,
        )
    stats, checks = [], []
    for w, (warm, start, end) in PERIODS.items():
        subset = {d: s for d, s in days.items() if warm <= d <= end}
        path = [b for b in bars if warm <= str(b.datetime.date()) <= end]
        opening = [b for i, b in enumerate(path) if i % 8 in (0, 7)]
        c = copy(a)
        c.warmup, c.start, c.end = warm, start, end
        for s, k in product(CASES, POLICIES):
            mode = "rollsix" if s == "touch" else "through"
            signals = None
            test = regression(k, w, s)
            for h in METHODS:
                direct = h == "intraday"
                meta = dict(
                    window=w, design=k, scenario=s, method=h, rep=0, capital=a.capital
                )
                e = PhaseEngine(
                    lab,
                    c,
                    rules,
                    # Keep all 8 ticks per day for the original 044 auction counters.
                    path if direct or w in ("early", "recent") else opening,
                    subset,
                    mode if direct else h,
                    sub if direct and s == "fine" else None,
                    signals,
                    mode,
                    design=k,
                    prior=prior if warm == "2017-01-01" else (),
                )
                e.run_backtesting()
                closed, valid = audit(e)
                checks.append(meta | valid | dict(regression=test))
                out = a.root / w / k / s / h
                out.mkdir(parents=True)
                if direct:
                    signals = next_open(e.ledger)
                    write(
                        out.parent / "signals.csv",
                        [
                            dict(day=d, buy="|".join(b), sell="|".join(x))
                            for d, (b, x) in signals.items()
                        ],
                    )
                for name, rows in (
                    ("daily", e.ledger),
                    ("fills", e.fills),
                    ("orders", e.tickets.values()),
                    ("closed", closed),
                ):
                    file = out / (name + ".csv")
                    write(file, rows)
                    if test and name in ("daily", "fills"):
                        check(
                            digest(file) == past[test][str(file.relative_to(a.root))],
                            f"old {file}",
                        )
                data = summary(e, closed)
                check(data["slippage"] == 0, "slippage")
                stats.append(meta | data)
                del e
            print(w, s, k, *(round(x["total"], 6) for x in stats[-3:]), flush=True)
            if len(stats) % 12 == 0:
                gc.collect()
    check(len(stats) == len(PERIODS) * len(CASES) * len(POLICIES) * 3, "jobs")
    check(sum(bool(r["regression"]) for r in checks) == 87, "old comparisons")
    rank(stats)
    for label, rows in (
        ("summary", stats),
        ("checks", checks),
        ("paired", list(paired(stats))),
    ):
        write(a.root / (label + ".csv"), rows)
    root_hash(a.root)


if __name__ == "__main__":
    replay(get_args())
