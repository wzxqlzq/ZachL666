"""Fixed family design, full replay, split cold starts, paired execution and audit."""

from collections import defaultdict
from copy import copy
from itertools import product
import csv
import gzip
import json
import gc
import numpy as np
from vnpy.alpha import AlphaLab
from studies.manage import digest
from ..strategies.grid_family import PLANS, CONTROLS, indicators, prior_baseline
from ..strategies.grid_book import GridEngine, sessions_for, fee_fn
from ..validation.grid_family import audit, reconcile_signal, check
from .positive_run import compressed
from .phase_replay import PERIODS, DATA_HASH, seeds, root_hash
from .report import write, metrics, METHODS
from .run import get_args, prepare
from .data import load
from .atr_accounts import BUDGETS, WINDOWS


def prior(a):
    key = json.loads((a.root / "source" / "atr_pins.json").read_bytes())["066"]
    folder = a.root.parent / "066"
    sums = folder / "SHA256SUMS"
    check(digest(sums) == key, "066 pin")
    p = folder / "accounts.csv"
    check(digest(p) + "  accounts.csv" in sums.read_text().splitlines(), "066 ledger")
    with p.open(encoding="utf-8-sig") as f:
        before = {
            (r["window"], r["scenario"], r["method"], r["design"]): r
            for r in csv.DictReader(f)
            if r["design"] in ("drip", "idle")
        }
    # Run 066 stores the distribution payments in its daily sheets only.
    files = set(sums.read_text().splitlines())
    for (w, s, h, k), row in before.items():
        amount = 0.0
        for book in BUDGETS[s]:
            path = folder / w / k / book / h / "daily.csv.gz"
            check(f"{digest(path)}  {path.relative_to(folder)}" in files, "066 daily")
            with gzip.open(path, "rt", encoding="utf-8-sig") as f:
                amount += sum(float(t["dividend"]) for t in csv.DictReader(f))
        row["dividend"] = round(amount, 2)
    return before


def combine(group, meta):
    net = sum(v[0] for v in group)
    positions = sum(v[1] for v in group)
    s = metrics([1000000] + list(net))

    def sumcol(key):
        return round(sum(v[2][key] for v in group), 6)

    keys = "equiv core reinvested net_shares holding execution fees dividend fills orders unfilled partial reduced blocked rejected ambiguity trades turnover saved closed open_slots".split()
    r = {k: sumcol(k) for k in keys}
    r.update(
        exposure=float(np.mean(positions / net)),
        within=s["drawdown"] >= -0.3,
        shares=sumcol("shares"),
        cash=sumcol("cash"),
        longest=max(v[2]["longest"] for v in group),
    )
    check(
        abs(s["end"] - 1e6 - r["holding"] - r["execution"] - r["dividend"] + r["fees"])
        < 0.0001,
        "decomposition",
    )
    return meta | s | r, net


def run_one(e, output, meta):
    e.run_backtesting()
    v = audit(e)
    p = e.policy
    n = len(e.ledger)
    activity = dict(
        v,
        shares=int(e.ledger[-1]["shares"]),
        cash=e.cash,
        ambiguity=e.ambiguous,
        unfilled=len(e.tickets) - len(e.fills),
        reduced=e.reduced,
        blocked=e.blocked,
        rejected=sum(t["status"] == "above_bid" for t in e.tickets.values()),
        partial=sum(0 < o.traded < o.volume for o in e.get_all_orders()),
        trades=sum(f["action"] not in ("core", "payout") for f in e.fills),
        turnover=round(sum(f["shares"] * f["price"] for f in e.fills), 2),
        saved=p.saved,
        closed=p.completed,
        open_slots=len(p.stack),
        longest=max([p.longest] + [p.days - g.day for g in p.stack]),
    )
    if not e.auction:
        signals = reconcile_signal(e.ledger, e.tape)
        write(
            output.parent / "signals.csv",
            [
                dict(
                    day=d,
                    core=x.get("core", 0),
                    payout=x.get("payout", 0),
                    delta=x.get("delta", 0),
                )
                for d, x in signals.items()
            ],
        )
    else:
        signals = None
    for name, rows in (
        ("daily", e.ledger),
        ("orders", e.tickets.values()),
        ("fills", e.fills),
    ):
        compressed(output / (name + ".csv.gz"), rows)
    net = np.array([r["nav"] for r in e.ledger])
    stock = np.array([r["shares"] * r["close"] for r in e.ledger])
    return (net, stock, activity), signals, dict(**meta, **v, days=n)


def periods(nav, days):
    months = {d[:7]: i for i, d in enumerate(days)}
    years = {d[:4]: i for i, d in enumerate(days)}

    def diff(i, j):
        return nav[j] / (1e6 if i < 0 else nav[i]) - 1

    y = list(years.values())
    annual = {
        label: diff(-1 if i == 0 else y[i - 1], y[i]) for i, label in enumerate(years)
    }
    full = [m for m in months if m != "2026-12"]
    roll = {
        m: diff(months[full[i - 36]], months[m]) for i, m in enumerate(full) if i >= 36
    }
    annual.update(
        first=diff(-1, years["2022"]), second=diff(years["2022"], len(days) - 1)
    )
    return annual, roll


def compare(rows, series, dates, old, output):
    ix = {(r["window"], r["scenario"], r["method"], r["design"]): r for r in rows}
    check(
        len(rows) == len(ix) == len(PLANS) * len(WINDOWS) * len(BUDGETS) * 3, "coverage"
    )
    reg = 0
    periods_rows = []
    for w, s, h in product(WINDOWS, BUDGETS, METHODS):
        ranking = []
        for k in PLANS:
            r = ix[w, s, h, k]
            if k in ("drip", "idle"):
                prev = old[w, s, h, k]
                for x in ("end", "equiv", "shares", "cash", "fees", "dividend"):
                    check(
                        abs(float(prev[x]) - r[x]) < 1e-5,
                        (w, s, h, k, x, prev[x], r[x]),
                    )
                reg += 1
            for c, label in (("drip", "drip"), (prior_baseline(k), "base")):
                b = ix[w, s, h, c]
                r["vs_" + label] = round(r["end"] - b["end"], 2)
                r["eq_" + label] = r["equiv"] - b["equiv"]
            r["rank"] = None
            if r["within"] and k not in CONTROLS:
                ranking.append(r)
            if w == "all" and h == "intraday":
                yearly, rolling = periods(series[s, k], dates)
                yb, rb = periods(series[s, "drip"], dates)
                for span, g, b in (("year", yearly, yb), ("rolling36", rolling, rb)):
                    for t, val in g.items():
                        periods_rows.append(
                            dict(
                                scenario=s,
                                design=k,
                                span=span,
                                period=t,
                                total=val,
                                drip=b[t],
                                excess=val - b[t],
                            )
                        )
                r["wins36"] = sum(rolling[t] > rb[t] + 1e-10 for t in rolling)
                r["count36"] = len(rb)
                r["med36"] = float(np.median([rolling[t] - rb[t] for t in rolling]))
            else:
                r.update(wins36=None, count36=None, med36=None)
        for i, r in enumerate(sorted(ranking, key=lambda x: -x["sharpe"]), 1):
            r["rank"] = i
    pairs = []
    for w, s, k in product(WINDOWS, BUDGETS, PLANS):
        a, b = (ix[w, s, h, k] for h in METHODS[1:])
        pairs.append(
            dict(
                window=w,
                scenario=s,
                design=k,
                auction=a["total"],
                guard02=b["total"],
                both=a["within"] and b["within"],
                delta=b["total"] - a["total"],
                low_sharpe=min(a["sharpe"], b["sharpe"]),
                deeper=min(a["drawdown"], b["drawdown"]),
                rank_a=a["rank"],
                rank_g=b["rank"],
                rank_change=a["rank"] != b["rank"],
                extra_a=a["vs_drip"],
                extra_g=b["vs_drip"],
            )
        )
    check(reg == 54, "066 controls")
    for name, items in (
        ("accounts", rows),
        ("paired", pairs),
        ("periods", periods_rows),
    ):
        write(output / (name + ".csv"), items)
    print("Controls verified", reg, "pairs", len(pairs), flush=True)


def run(a):
    rules, h = prepare(a)
    check(
        (a.market, a.symbol, a.capital, a.zero_slip_commission, a.atr_n, a.daily_atr)
        == ("CN", "601288.SSE", 1000000, 0.000084, 14, False),
        "settings",
    )
    bars, sub, days = load(a, rules, h, archive_close=True)
    check(digest(a.root / "quality.csv") == DATA_HASH, "quality")
    old = prior(a)
    exp = fee_fn(rules, a.symbol)
    info = indicators(bars, seeds(a), days)
    chunks = sessions_for(bars, sub)
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    rows, checks, series = [], [], {}
    write(
        a.root / "methods.csv",
        [
            dict(design=k, group=g, name=n, detail=d, control=prior_baseline(k))
            for k, (g, n, d) in PLANS.items()
        ],
    )
    write(
        a.root / "indicators_fen.csv",
        [
            dict(day=d, **{p: getattr(q, p) for p in q.__slots__})
            for d, q in info.items()
        ],
    )
    endpoints = [b for i, b in enumerate(bars) if i % 8 in (0, 7)]
    for w in WINDOWS:
        c = copy(a)
        _, c.start, c.end = PERIODS[w]
        sessions = {d: v for d, v in days.items() if c.start <= d <= c.end}
        path = [b for b in endpoints if str(b.datetime.date()) in sessions]
        for s, k in product(BUDGETS, PLANS):
            group = defaultdict(list)
            for label in BUDGETS[s]:
                c.capital = 1000000 // len(BUDGETS[s])
                mode = "rollsix" if label in ("touch", "half_t") else "through"
                sig = None
                for method in METHODS:
                    direct = method == "intraday"
                    e = GridEngine(
                        lab,
                        c,
                        rules,
                        path,
                        sessions,
                        mode if direct else method,
                        None,
                        sig,
                        mode,
                        key=k,
                        infos=info,
                        chunks=chunks,
                        expense=exp,
                    )
                    output = a.root / w / k / label / method
                    output.mkdir(parents=True)
                    meta = dict(window=w, scenario=s, method=method, design=k)
                    result, next_signal, v = run_one(
                        e, output, dict(**meta, book=label)
                    )
                    if direct:
                        sig = next_signal
                    group[method].append(result)
                    checks.append(v)
                    del e
            for method in METHODS:
                row, net = combine(
                    group[method], dict(window=w, scenario=s, method=method, design=k)
                )
                rows.append(row)
                if w == "all" and method == "intraday":
                    series[s, k] = net
                if k in ("drip", "idle"):
                    check(
                        abs(float(old[w, s, method, k]["end"]) - row["end"]) < 1e-5,
                        (w, k, s, method, old[w, s, method, k]["end"], row["end"]),
                    )
            if len(rows) % 12 == 0:
                gc.collect()
            print(
                w,
                s,
                k,
                round(rows[-3]["end"], 2),
                rows[-3]["equiv"],
                rows[-3]["trades"],
                flush=True,
            )
    write(a.root / "checks.csv", checks)
    check(len(checks) == len(PLANS) * 36, "all ledgers")
    compare(rows, series, list(days), old, a.root)
    root_hash(a.root)


if __name__ == "__main__":
    run(get_args())
