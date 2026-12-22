"""Dividend cash deployment and separate half-sized execution accounts."""

from copy import copy
from itertools import product
import gc
import json

from vnpy.alpha import AlphaLab
from studies.manage import digest
from ..strategies.phase import PhaseGrid, PhaseEngine
from ..strategies.ladders import down
from ..validation.audit import audit, check
from .phase_analysis import CUTS
from .phase_replay import PERIODS, frozen
from .decade_replay import DATA_HASH, seeds, paired, root_hash, rank
from .run import get_args, prepare
from .data import load
from .report import next_open, write, summary, METHODS, metrics

SPLIT = ("hold", "shallow", "blend", "core30", "core50", "half_ride")


class ReinvestGrid(PhaseGrid):
    def quote(self, atr, mark, event):
        self.cancel_all()
        e = self.strategy_engine
        if not self.lots or e.dividend > 0:
            key = "core" if not self.lots else "div" + e.day
            # Buy from available cash only, including money left after lot rounding.
            e.bid(key, min(e.session.upper, down(mark * 1.02)), e.cash)


class ReinvestEngine(PhaseEngine):
    grid_type = ReinvestGrid

    def allocation(self, leg):
        return 1.0


def cuts(rows):
    for p, (start, end) in CUTS.items():
        base = next((r["nav"] for r in reversed(rows) if r["day"] < start), 1_000_000)
        part = [r for r in rows if start <= r["day"] <= end]
        yield dict(
            period=p,
            first=part[0]["day"],
            last=part[-1]["day"],
            start=base,
            profit=part[-1]["nav"] - base,
            **metrics([base] + [r["nav"] for r in part]),
        )


def run(a):
    rules, dbhash = prepare(a)
    check(
        (a.symbol, a.market, a.capital, a.atr_n, a.daily_atr, a.zero_slip_commission)
        == ("601288.SSE", "CN", 1000000, 14, False, 0.000084),
        "settings",
    )
    bars, sub, days = load(a, rules, dbhash, archive_close=True)
    del sub
    check(digest(a.root / "quality.csv") == DATA_HASH, "data")
    prior = seeds(a)
    past = frozen(a)
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    with (a.root / "plan.json").open("x") as f:
        json.dump(dict(panels=PERIODS, split=SPLIT), f, indent=2)
    stats, checks, slices = [], [], []
    halves = {}
    for w, (warm, start, end) in PERIODS.items():
        path = [b for b in bars if warm <= str(b.datetime.date()) <= end]
        opening = [b for i, b in enumerate(path) if i % 8 in (0, 7)]
        subset = {d: s for d, s in days.items() if warm <= d <= end}
        c = copy(a)
        c.warmup, c.start, c.end = warm, start, end
        jobs = [("hold", "reinvest")]
        if w == "all":
            jobs.extend(product(SPLIT, ("half_t", "half_x")))
        for k, s in jobs:
            cash = s == "reinvest"
            c.capital = 1000000 if cash else 500000
            engine = ReinvestEngine if cash else PhaseEngine
            test = (
                ""
                if cash or k not in SPLIT[:3]
                else "blend"
                if k == "blend"
                else "prospective"
            )
            mode = "rollsix" if s == "half_t" else "through"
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
                    None,
                    signals,
                    mode,
                    design=k,
                    prior=prior if warm == "2017-01-01" else (),
                )
                e.run_backtesting()
                closed, valid = audit(e)
                checks.append(meta | valid | dict(regression=test))
                if cash:
                    check(not closed and len(e.fills) > 0, "hold")
                    if direct:
                        check(
                            all(subset[t["day"]].dividend > 0 for t in e.fills[1:]),
                            "payout",
                        )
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
                stats.append(meta | summary(e, closed))
                if w == "all":
                    if cash:
                        slices.extend(
                            dict(design="reinvest", method=h, **r)
                            for r in cuts(e.ledger)
                        )
                    elif s == "half_t":
                        halves[k, h] = e.ledger
                    else:
                        merged = []
                        for left, right in zip(
                            halves.pop((k, h)), e.ledger, strict=True
                        ):
                            check(left["day"] == right["day"], "date")
                            merged.append(
                                dict(
                                    day=left["day"],
                                    nav=round(left["nav"] + right["nav"], 6),
                                )
                            )
                        slices.extend(
                            dict(design=k, method=h, **r) for r in cuts(merged)
                        )
                        write(out / "combined.csv", merged)
                del e
            gc.collect()
            print(w, k, s, *(round(r["total"], 6) for r in stats[-3:]))
    check(
        not halves
        and len(stats) == 63
        and sum(bool(x["regression"]) for x in checks) == 18,
        "complete",
    )
    rank(stats)
    for label, rows in (
        ("summary", stats),
        ("checks", checks),
        ("paired", list(paired(stats))),
        ("slices", slices),
    ):
        write(a.root / (label + ".csv"), rows)
    root_hash(a.root)


if __name__ == "__main__":
    run(get_args())
