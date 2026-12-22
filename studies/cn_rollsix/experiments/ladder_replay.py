"""Run one fixed ABC window. Retain all accounts, including controls."""

from dataclasses import asdict
from itertools import product
import json
import numpy as np
from vnpy.alpha import AlphaLab
from studies.manage import digest
from ..strategies.ladders import LadderEngine, PLANS
from ..strategies.engine import StockEngine
from ..validation.audit import audit, check
from .data import load
from .report import METHODS, metrics, next_open, summary, write
from .run import get_args, prepare

ORIGINAL_FILLS = {
    "rollsix": "9f10412c08ee411e11311825e5ff7bc2c79765ce66efd18ec930c780e03d241f",
    "rollsix__auction": "65c16afbe7195097a2a205d2d7c94a972f06315d3790cbb5e33d931acefd1b2a",
    "rollsix__guard02": "91979baad23dffa032469744a640bea2dfe7c6786f5545d16c086eb109e63590",
    "through": "b38831913faa6fc58dde52e3e5c9c06d70ce4fdc783d70bcf9301f12c0771632",
    "through__auction": "d8539e60f4fd92ed380ad5f39afa59fe377cbfa2d3e2078e77c5f2ddf76537af",
    "through__guard02": "2d2ac54a9f8463eed077a2201c8ce4a0efa7419b6835868c8e60880d540c15d1",
}
WINDOWS = {
    ("2023-01-01", "2025-12-31"): (
        "recent",
        "4b8e0d4b8d6f5fd142cf38d07a6181957fe02089a7f87bc0be33076bd4eee821",
    ),
    ("2020-03-01", "2022-12-31"): (
        "early",
        "1f11ca018c9817eaab65d6ccf9a28328a4b64010ec3e8488e99860ff9e58f1e1",
    ),
}


def run(a):
    rules, dbhash = prepare(a)
    window, quality = WINDOWS[a.start, a.end]
    check(
        (
            a.market,
            a.symbol,
            a.atr_n,
            a.daily_atr,
            a.capital,
            a.atr_parameter,
            a.atr_offset,
            a.step,
            a.zero_slip_commission,
        )
        == ("CN", "601288.SSE", 14, False, 1_000_000, 1, 0, 0.5, 0.000084),
        "Settings",
    )
    bars, sub, sessions = load(a, rules, dbhash)
    check(digest(a.root / "quality.csv") == quality, "Input version changed")
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    names = set(PLANS)
    with (a.root / "plans.json").open("x") as f:
        json.dump(
            {k: asdict(v) for k, v in PLANS.items()}, f, ensure_ascii=False, indent=2
        )
    accounts, checks, years, pairs = [], [], [], []
    for plan, minutes, mode in product(PLANS, (30, 5), ("rollsix", "through")):
        signals = None
        group = a.root / f"{plan}_{minutes}_{mode}"
        group.mkdir()
        for method in METHODS:
            case = mode if method == "intraday" else method
            kw = {} if plan == "original" else {"plan": PLANS[plan]}
            cls = StockEngine if plan == "original" else LadderEngine
            e = cls(
                lab,
                a,
                rules,
                bars,
                sessions,
                case,
                sub if minutes == 5 and method == "intraday" else None,
                signals,
                mode,
                **kw,
            )
            e.run_backtesting()
            closed, validation = audit(e)
            folder = group / method
            folder.mkdir()
            key = dict(
                window=window, plan=plan, minutes=minutes, mode=mode, method=method
            )
            for file, rows in [
                ("orders", e.tickets.values()),
                ("fills", e.fills),
                ("daily", e.ledger),
                ("closed", closed),
            ]:
                write(folder / (file + ".csv"), rows)
            actual = digest(folder / "fills.csv")
            original = window == "recent" and plan == "original" and minutes == 30
            if original:
                label = mode if method == "intraday" else mode + "__" + method
                check(actual == ORIGINAL_FILLS[label], f"012 mismatch {label}")
            if method == "intraday":
                signals = next_open(e.ledger)
                write(
                    group / "signals.csv",
                    [
                        dict(day=k, buy="|".join(b), sell="|".join(s))
                        for k, (b, s) in signals.items()
                    ],
                )
            checks.append(
                key | validation | dict(original_check=original, trade_sha256=actual)
            )
            stats = summary(e, closed)
            exposure = [r["close"] * r["shares"] / r["nav"] for r in e.ledger]
            pnl = sum(x["net"] for x in closed)
            stats.update(
                exposure=np.mean(exposure),
                turnover=sum(r["shares"] * r["price"] for r in e.fills),
                closed_net=pnl,
                open_net=stats["end"] - e.capital - pnl,
                final_weight=exposure[-1],
                held_days=sum(x > 0 for x in exposure),
            )
            accounts.append(key | stats)
            start = e.capital
            for year in sorted({r["day"][:4] for r in e.ledger}):
                portion = [r["nav"] for r in e.ledger if r["day"].startswith(year)]
                years.append(key | dict(year=year, **metrics([start] + portion)))
                start = portion[-1]
            del e
        direct, auction, guard = accounts[-3:]
        pairs.append(
            dict(
                window=window,
                plan=plan,
                minutes=minutes,
                mode=mode,
                both_pass=auction["within_30pct"] and guard["within_30pct"],
                lower_sharpe=min(auction["sharpe"], guard["sharpe"]),
                deeper_drawdown=min(auction["drawdown"], guard["drawdown"]),
                return_delta=guard["total"] - auction["total"],
            )
        )
        print(
            group.name,
            round(direct["total"], 5),
            round(direct["drawdown"], 5),
            direct["sells"],
        )
    expected = set(product(names, (30, 5), ("rollsix", "through"), METHODS))
    check(
        len(accounts) == len(expected)
        and {(r["plan"], r["minutes"], r["mode"], r["method"]) for r in accounts}
        == expected,
        "unpaired",
    )
    for method in ("auction", "guard02"):
        for minutes, mode in product((30, 5), ("rollsix", "through")):
            passing = sorted(
                [
                    r
                    for r in accounts
                    if (r["method"], r["minutes"], r["mode"], r["within_30pct"])
                    == (method, minutes, mode, True)
                    and r["plan"] not in ("hold", "hold33")
                ],
                key=lambda r: -r["sharpe"],
            )
            for rank, r in enumerate(passing, 1):
                r["rank"] = rank
    for r in accounts:
        r.setdefault("rank", "")
    for name, data in [
        ("summary", accounts),
        ("annual", years),
        ("checks", checks),
        ("paired", pairs),
    ]:
        write(a.root / (name + ".csv"), data)
    with (a.root / "SHA256SUMS").open("x") as f:
        for p in sorted(a.root.rglob("*")):
            rel = p.relative_to(a.root)
            if p.is_file() and rel.parts[0] not in {
                "lab",
                "tmp",
                "main.log",
                "SHA256SUMS",
            }:
                f.write(f"{digest(p)}  {rel}\n")


if __name__ == "__main__":
    run(get_args())
