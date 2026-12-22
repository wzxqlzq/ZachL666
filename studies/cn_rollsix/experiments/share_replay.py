"""ABC share accumulation, complete ledger and auction controls."""

from collections import defaultdict
from copy import copy
from dataclasses import asdict
import gc
from itertools import product
import json
from statistics import fmean

from vnpy.alpha import AlphaLab
from studies.manage import digest
from ..strategies.shares import ShareEngine, PLANS, BENCH, lots_for
from ..validation.audit import check, audit, FEES
from .phase_replay import PERIODS, DATA_HASH, seeds, paired, root_hash
from .run import get_args, prepare
from .data import load
from .report import next_open, write, summary, METHODS


def inventory(e):
    sales = {}
    spare = {}
    by_day = defaultdict(list)
    for f in e.fills:
        by_day[f["day"]].append(f)
    first = payout = delta = 0
    rounds = iter(e.rounds)
    for row in e.ledger:
        day = row["day"]
        for f in by_day[day]:
            k = f["leg"]
            n = int(f["shares"])
            value = f["price"] * n
            fee = sum(f[x] for x in FEES)
            if f["side"] == "SELL":
                check(k not in sales, "short")
                sales[k] = (n, round(value - fee + spare.pop(k, 0), 6))
            elif k in sales:
                previous, budget = sales.pop(k)
                q = next(rounds)
                check(
                    q["leg"] == k and q["buy"] == day and q["net"] == n - previous,
                    "cycle",
                )
                check(
                    value + fee <= budget + 1e-6
                    and abs(q["cash"] - (budget - value - fee)) < 1e-5,
                    "earmark",
                )
                if getattr(e, "retain", False):
                    spare[k] = round(budget - value - fee, 6)
                delta += n - previous
            elif k.startswith("div"):
                payout += n
            else:
                first += n
        out = sum(v[0] for v in sales.values())
        reserved = sum(v[1] for v in sales.values()) + sum(spare.values())
        held = int(row["shares"])
        check(
            first + payout + delta - out == held and row["cash"] >= reserved - 1e-6,
            "shares",
        )

        def fee_for(n, price, day=day):
            return e.rules.costs(
                e.vt,
                day,
                "BUY",
                n,
                price,
                commission=e.zero_slip_commission,
                minimum=5.0,
            )["total"]

        extra = lots_for(row["cash"], row["close"], fee_for)
        yield dict(
            day=day,
            initial=first,
            payout=payout,
            cycle=delta,
            out=out,
            held=held,
            cash=row["cash"],
            earmarked=round(reserved, 2),
            buyable=extra,
            equiv=held + extra,
            close=row["close"],
            nav=row["nav"],
            dividend=row["dividend"],
        )
    check(
        next(rounds, None) is None and set(e.wallets) == set(sales),
        "unfinished inventory",
    )


def work(plans):
    for w in PERIODS:
        for k in plans:
            yield w, k, "through"
    for s, k in product(("fine", "touch", "half_t", "half_x"), plans):
        yield "all", k, s


def ranking(stats):
    groups = defaultdict(list)
    for r in stats:
        r["rank"] = ""
        if r["design"] not in BENCH and r["within_30pct"]:
            groups[r["window"], r["scenario"], r["method"]].append(r)
    for g in groups.values():
        for i, r in enumerate(sorted(g, key=lambda x: -x["sharpe"]), 1):
            r["rank"] = i


def run(a, plans=PLANS, engine=ShareEngine):
    rules, dbhash = prepare(a)
    check(
        (a.symbol, a.market, a.capital, a.atr_n, a.daily_atr, a.zero_slip_commission)
        == ("601288.SSE", "CN", 1000000, 14, False, 0.000084),
        "settings",
    )
    bars, sub, days = load(a, rules, dbhash, archive_close=True)
    check(digest(a.root / "quality.csv") == DATA_HASH, "coverage")
    prior = seeds(a)
    version, sha = json.loads((a.root / "source" / "phase_pin.json").read_bytes())[
        "extra"
    ]
    manifest = a.root.parent / version / "SHA256SUMS"
    check(digest(manifest) == sha, "pinned dividend baseline")
    frozen = {
        p: h for h, p in (x.split("  ", 1) for x in manifest.read_text().splitlines())
    }
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    with (a.root / "plan.json").open("x") as f:
        json.dump(
            dict(
                panels=PERIODS,
                jobs=list(work(plans)),
                settings={k: asdict(v) for k, v in plans.items()},
            ),
            f,
            indent=2,
            ensure_ascii=False,
        )
    stats, checks = [], []
    current = None
    for w, k, s in work(plans):
        if current != w:
            warm, start, end = PERIODS[w]
            c = copy(a)
            c.warmup, c.start, c.end = warm, start, end
            path = [b for b in bars if warm <= str(b.datetime.date()) <= end]
            opening = [b for i, b in enumerate(path) if i % 8 in (0, 7)]
            subset = {d: d0 for d, d0 in days.items() if warm <= d <= end}
            current = w
        c.capital = 500000 if s.startswith("half") else 1000000
        mode = "rollsix" if s in ("touch", "half_t") else "through"
        signals = None
        for h in METHODS:
            direct = h == "intraday"
            meta = dict(
                window=w, design=k, scenario=s, method=h, rep=0, capital=c.capital
            )
            e = engine(
                lab,
                c,
                rules,
                path if direct else opening,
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
            test = k == "drip" and s == "through"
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
            inv = list(inventory(e))
            for name, rows in (
                ("daily", e.ledger),
                ("fills", e.fills),
                ("orders", e.tickets.values()),
                ("closed", closed),
                ("cycles", e.rounds),
                ("inventory", inv),
            ):
                file = out / (name + ".csv")
                write(file, rows)
                if test and name in ("daily", "fills"):
                    check(
                        digest(file) == frozen[f"{w}/hold/reinvest/{h}/{name}.csv"],
                        f"056 {file}",
                    )
            data = summary(e, closed)
            check(
                data["slippage"] == 0 and len(closed) == len(e.rounds) + len(e.wallets),
                "fills",
            )
            last = inv[-1]
            check(last["initial"] > 0, "initial position")
            fields = "initial payout cycle out held cash earmarked buyable equiv close".split()
            stats.append(
                meta
                | data
                | {f: last[f] for f in fields}
                | dict(
                    cycles=len(e.rounds),
                    positive=sum(q["net"] > 0 for q in e.rounds),
                    negative=sum(q["net"] < 0 for q in e.rounds),
                    deadline=sum(q["reason"] == "deadline" for q in e.rounds),
                    away=sum(bool(t["out"]) for t in inv),
                    exposure=fmean(t["held"] * t["close"] / t["nav"] for t in inv),
                )
            )
            del e
        print(
            w,
            s,
            k,
            *(r["equiv"] for r in stats[-3:]),
            "actual",
            stats[-3]["held"],
            "cycles",
            stats[-3]["cycles"],
            flush=True,
        )
        if len(stats) % 9 == 0:
            gc.collect()
    check(
        len(stats) == 3 * len(list(work(plans)))
        and sum(r["regression"] for r in checks) == 27,
        "jobs",
    )
    ranking(stats)
    for name, rows in (
        ("summary", stats),
        ("checks", checks),
        ("paired", list(paired(stats))),
    ):
        write(a.root / (name + ".csv"), rows)
    root_hash(a.root)


if __name__ == "__main__":
    run(get_args())
