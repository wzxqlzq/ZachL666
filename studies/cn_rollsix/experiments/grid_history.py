"""Run the locked 35+4 panel before 2021, without a parameter search."""

from copy import copy
from collections import defaultdict
import gc
import json
from itertools import product
from vnpy.alpha import AlphaLab
from studies.manage import digest
from .run import get_args
from .grid_history_data import load_history, features
from .phase_replay import root_hash
from .report import write, METHODS, metrics
from .grid_compare import combine, run_one
from .atr_accounts import BUDGETS
from ..strategies.grid_book import sessions_for
from ..strategies.grid_history import HistoricalEngine, expense
from ..strategies.grid_inventory import EXTRA
from ..strategies.grid_family import PLANS, CONTROLS, prior_baseline
from ..validation.audit import check

METHOD_LIST = PLANS | EXTRA
SEGMENTS = {
    "all": ("2010-07-16", "2020-12-31"),
    "new": ("2010-07-16", "2016-12-31"),
    "overlap": ("2017-01-03", "2020-12-31"),
    "decade": ("2011-01-04", "2020-12-31"),
}
for year in range(2010, 2021):
    SEGMENTS[str(year)] = (max(f"{year}-01-01", "2010-07-16"), f"{year}-12-31")


def subperiods(nav, dates):
    starts = [(str(y), str(y), str(y)) for y in range(2010, 2021)] + [
        ("new", "2010", "2016"),
        ("overlap", "2017", "2020"),
    ]
    for name, lo, hi in starts:
        first = next(i for i, d in enumerate(dates) if d[:4] >= lo)
        last = max(i for i, d in enumerate(dates) if d[:4] <= hi)
        before = nav[first - 1] if first else 1000000
        yield dict(
            period=name, start_value=before, **metrics([before, *nav[first : last + 1]])
        )


def finalize(output, rows, tests, segments):
    ix = {(r["window"], r["scenario"], r["method"], r["design"]): r for r in rows}
    check(len(ix) == len(rows) == 39 * 17 * 3, "accounts")
    check(len(tests) == 39 * 18 * 3 and len(segments) == 39 * 13 * 3, "ledger count")
    pairs = []
    for w in SEGMENTS:
        for s in BUDGETS if w == "all" else ["through"]:
            for h in METHODS:
                selected = []
                for k in METHOD_LIST:
                    r = ix[w, s, h, k]
                    for label, base in (("drip", "drip"), ("base", prior_baseline(k))):
                        b = ix[w, s, h, base]
                        r["vs_" + label] = round(r["end"] - b["end"], 2)
                        r["eq_" + label] = r["equiv"] - b["equiv"]
                    r["rank"] = None
                    if r["within"] and k not in CONTROLS:
                        selected.append(r)
                for r in selected:
                    r["rank"] = 1 + sum(
                        other["sharpe"] > r["sharpe"] + 1e-12 for other in selected
                    )
            for k in METHOD_LIST:
                a, b = (ix[w, s, h, k] for h in ("auction", "guard02"))
                pairs.append(
                    dict(
                        window=w,
                        scenario=s,
                        design=k,
                        auction=a["total"],
                        guard02=b["total"],
                        vs_a=a["vs_drip"],
                        vs_g=b["vs_drip"],
                        delta=b["total"] - a["total"],
                        low_sharpe=min(a["sharpe"], b["sharpe"]),
                        worst=min(a["drawdown"], b["drawdown"]),
                        rank_a=a["rank"],
                        rank_g=b["rank"],
                        changed=a["rank"] != b["rank"],
                        both=a["within"] and b["within"],
                    )
                )
    for file, items in (
        ("accounts", rows),
        ("pairs", pairs),
        ("checks", tests),
        ("continuous", segments),
    ):
        write(output / (file + ".csv"), items)
    print("Ledgers", len(tests), "groups", len(rows), "pairs", len(pairs), flush=True)


def replay(a, rules, actions, days, bars, sub, info, osc):
    pin = json.loads((a.root / "source" / "grid_history_inputs.json").read_text())
    for name, sha in pin.items():
        check(digest(a.root / name) == sha, "data pin " + name)
    cases = list(METHOD_LIST)
    write(
        a.root / "methods.csv",
        [
            dict(design=k, group=g, name=n, detail=d, base=prior_baseline(k))
            for k, (g, n, d) in METHOD_LIST.items()
        ],
    )
    counts = {day: i + 1 for i, day in enumerate(days)}
    chunks = sessions_for(bars, sub)
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    endpoints = [b for i, b in enumerate(bars) if i % 8 in (0, 7)]
    rows, checks, segments = [], [], []
    for w, (start, end) in SEGMENTS.items():
        c = copy(a)
        c.start = start
        c.end = end
        sessions = {d: v for d, v in days.items() if start <= d <= end}
        path = [b for b in endpoints if str(b.datetime.date()) in sessions]
        for s, k in product(BUDGETS if w == "all" else ["through"], cases):
            group = defaultdict(list)
            for label in BUDGETS[s]:
                c.capital = 1000000 // len(BUDGETS[s])
                mode = "rollsix" if label in ("half_t", "touch") else "through"
                sig = None
                for method in METHODS:
                    direct = method == "intraday"
                    e = HistoricalEngine(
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
                        expense=expense,
                        osc=osc,
                        actions=actions,
                        counts=counts,
                    )
                    out = a.root / w / k / label / method
                    out.mkdir(parents=True)
                    meta = dict(window=w, scenario=s, method=method, design=k)
                    result, tomorrow, v = run_one(e, out, dict(**meta, book=label))
                    if direct:
                        sig = tomorrow
                    checks.append(
                        v
                        | dict(
                            released=e.released,
                            max_receivable=max(x["receivable"] for x in e.ledger),
                        )
                    )
                    group[method].append(result)
                    del e
            for method in METHODS:
                row, nav = combine(
                    group[method], dict(window=w, scenario=s, method=method, design=k)
                )
                rows.append(row)
                if w == "all" and s == "through":
                    segments.extend(
                        dict(design=k, method=method, **r)
                        for r in subperiods(nav, list(days))
                    )
            if len(rows) % 36 == 0:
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
    finalize(a.root, rows, checks, segments)


if __name__ == "__main__":
    a = get_args()
    rules, actions, days, prior, bars, sub = load_history(a)
    info, osc = features(bars, prior, days)
    print(len(days), len(bars), len(info), flush=True)
    if not a.check_data:
        replay(a, rules, actions, days, bars, sub, info, osc)
    root_hash(a.root)
