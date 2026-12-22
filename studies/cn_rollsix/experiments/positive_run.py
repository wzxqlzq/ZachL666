"""Run independent positive T accounts and the two open-auction alternatives."""

import csv
import gc
import gzip
import json
from copy import copy
from dataclasses import asdict
from statistics import fmean

from vnpy.alpha import AlphaLab
from studies.manage import digest
from ..strategies.positive import PLANS, PositiveEngine, tomorrow
from ..validation.audit import check
from ..validation.positive import verify_positive
from .run import get_args, prepare
from .data import load
from .phase_replay import PERIODS, DATA_HASH, seeds, paired, root_hash
from .report import METHODS, summary, write
from .share_replay import work
from .export import read


def compressed(path, rows):
    if not rows:
        return
    with gzip.open(path, "xt", encoding="utf-8", newline="", compresslevel=2) as stream:
        w = csv.DictWriter(stream, fieldnames=next(iter(rows)))
        w.writeheader()
        w.writerows(rows)


def check_drip(root, e, past, out):
    for name in ("daily", "fills"):
        ref = root / f"{name}.csv"
        check(digest(ref) == past[str(ref.relative_to(root.parents[3]))], "pin")
        if name == "fills":
            check(digest(out / "fills.csv") == digest(ref), f"fills {root}")
        else:
            for a, b in zip(e.ledger, read(ref), strict=True):
                check(
                    a["day"] == b["day"]
                    and all(
                        abs(a[t] - float(b[t])) < 1e-6
                        for t in ("nav", "shares", "dividend", "cash", "close")
                    ),
                    "drip",
                )


def run(a, plans=PLANS, engine=PositiveEngine):
    rules, dbhash = prepare(a)
    check(
        (a.market, a.symbol, a.capital, a.zero_slip_commission, a.atr_n, a.daily_atr)
        == ("CN", "601288.SSE", 1000000, 0.000084, 14, False),
        "settings",
    )
    bars, sub, days = load(a, rules, dbhash, archive_close=True)
    check(digest(a.root / "quality.csv") == DATA_HASH, "price paths")
    prior = seeds(a)
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    n, sha = json.loads((a.root / "source" / "phase_pin.json").read_bytes())["extra"]
    ref = a.root.parent / n
    check(digest(ref / "SHA256SUMS") == sha, "056")
    past = {
        file: key
        for key, file in (
            r.split("  ", 1) for r in (ref / "SHA256SUMS").read_text().splitlines()
        )
    }
    jobs = list(work(plans))
    with (a.root / "plan.json").open("x") as f:
        json.dump(
            dict(
                plans={k: asdict(v) for k, v in plans.items()},
                jobs=jobs,
                windows=PERIODS,
            ),
            f,
            indent=2,
        )
    current = None
    stats, checks = [], []
    for w, k, s in jobs:
        if w != current:
            current = w
            warm, start, end = PERIODS[w]
            c = copy(a)
            c.warmup, c.start, c.end = warm, start, end
            subset = {d: m for d, m in days.items() if warm <= d <= end}
            path = [b for b in bars if warm <= str(b.datetime.date()) <= end]
            opening = [b for i, b in enumerate(path) if i % 8 in (0, 7)]
        c.capital = 500000 if s.startswith("half") else 1000000
        case = "rollsix" if s in ("touch", "half_t") else "through"
        signals = None
        for h in METHODS:
            direct = h == "intraday"
            e = engine(
                lab,
                c,
                rules,
                path if direct else opening,
                subset,
                case if direct else h,
                sub if direct and s == "fine" else None,
                signals,
                case,
                design=k,
                prior=prior if warm == "2017-01-01" else (),
            )
            e.run_backtesting()
            valid = verify_positive(e)
            out = a.root / w / k / s / h
            out.mkdir(parents=True)
            if direct:
                signals = tomorrow(e.ledger, e.fills)
                write(
                    out.parent / "signals.csv",
                    [dict(day=d, tasks="|".join(seq)) for d, seq in signals.items()],
                )
            write(out / "fills.csv", e.fills)
            compressed(out / "orders.csv.gz", e.tickets.values())
            compressed(out / "daily.csv.gz", e.ledger)
            compressed(out / "cycles.csv.gz", e.rounds)
            regression = k == "drip" and s == "through"
            if regression:
                check_drip(ref / w / "hold" / "reinvest" / h, e, past, out)
            meta = dict(
                window=w, design=k, scenario=s, method=h, capital=c.capital, rep=0
            )
            checks.append(meta | valid | dict(regression=regression))
            data = summary(e, [dict(net=q["surplus"]) for q in e.rounds])
            data.pop("win_rate")
            check(data["slippage"] == 0, "slip")
            last = e.ledger[-1]
            flds = "initial div_buys kept cash seed pot open_qty open_cash open_div open_days open_pnl equiv extra close".split()
            stats.append(
                meta
                | data
                | {z: last[z] for z in flds}
                | dict(
                    sameday=sum(q["duration"] == 0 for q in e.rounds),
                    longest=max(
                        [q["duration"] for q in e.rounds] + [last["open_days"]]
                    ),
                    locked=sum(x["open_qty"] > 0 for x in e.ledger),
                    surplus=round(sum(q["surplus"] for q in e.rounds), 2),
                    exposure=fmean(
                        t["shares"] * t["close"] / t["nav"] for t in e.ledger
                    ),
                )
            )
            del e
        print(
            w,
            k,
            s,
            *(int(t["equiv"]) for t in stats[-3:]),
            stats[-3]["kept"],
            stats[-3]["open_qty"],
            flush=True,
        )
        if len(stats) % 12 == 0:
            gc.collect()
    check(
        len(stats) == len(jobs) * 3 and sum(t["regression"] for t in checks) == 27,
        "run size",
    )
    for t in stats:
        t["rank"] = ""
        if t["within_30pct"] and plans[t["design"]].active:
            t["rank"] = 1 + sum(
                r["within_30pct"]
                and plans[r["design"]].active
                and all(t[z] == r[z] for z in ("window", "scenario", "method"))
                and r["sharpe"] > t["sharpe"]
                for r in stats
            )
    for name, rows in (
        ("summary", stats),
        ("checks", checks),
        ("paired", list(paired(stats))),
    ):
        write(a.root / (name + ".csv"), rows)
    root_hash(a.root)


if __name__ == "__main__":
    run(get_args())
