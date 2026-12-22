"""Calendar-year cold starts (no changes to the fixed families) and inventory addendum."""

from itertools import product
from copy import copy
from collections import defaultdict
import gc
from vnpy.alpha import AlphaLab
from studies.manage import digest
from ..strategies.grid_family import PLANS, CONTROLS, prior_baseline, indicators
from ..strategies.grid_book import sessions_for, fee_fn
from ..strategies.grid_inventory import EXTRA, InventoryEngine, rsi_map
from ..validation.audit import check
from .grid_compare import combine, run_one, periods, prior
from .data import load
from .report import write, METHODS
from .run import prepare, get_args
from .phase_replay import DATA_HASH, seeds, PERIODS, root_hash
from .atr_accounts import BUDGETS, WINDOWS


def run(a):
    rules, sha = prepare(a)
    check(
        (a.market, a.symbol, a.capital, a.zero_slip_commission, a.atr_n, a.daily_atr)
        == ("CN", "601288.SSE", 1000000, 0.000084, 14, False),
        "settings",
    )
    bars, sub, days = load(a, rules, sha, archive_close=True)
    check(digest(a.root / "quality.csv") == DATA_HASH, "quality")
    old = prior(a)
    exp = fee_fn(rules, a.symbol)
    pre = seeds(a)
    info = indicators(bars, pre, days)
    osc = rsi_map(pre, days)
    clusters = sessions_for(bars, sub)
    lab = AlphaLab(str(a.root / "lab"))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    panels = PLANS | EXTRA
    write(
        a.root / "methods.csv",
        [
            dict(design=k, group=g, name=n, detail=d, control=prior_baseline(k))
            for k, (g, n, d) in panels.items()
        ],
    )
    endpoints = [b for i, b in enumerate(bars) if i % 8 in (0, 7)]
    years = tuple(str(i) for i in range(2017, 2027))
    rows, checks, profiles = [], [], []
    for w in WINDOWS + years:
        c = copy(a)
        if w in years:
            c.start, c.end = w + "-01-01", min(w + "-12-31", a.end)
            cases = {"through": BUDGETS["through"]}
            designs = list(panels)
        else:
            _, c.start, c.end = PERIODS[w]
            cases = BUDGETS
            designs = [k for k in PLANS if k in CONTROLS] + list(EXTRA)
        sessions = {d: v for d, v in days.items() if c.start <= d <= c.end}
        path = [b for b in endpoints if str(b.datetime.date()) in sessions]
        for s, k in product(cases, designs):
            g = defaultdict(list)
            for label in cases[s]:
                c.capital = 1000000 // len(cases[s])
                mode = "rollsix" if label in ("touch", "half_t") else "through"
                sig = None
                for m in METHODS:
                    direct = m == "intraday"
                    e = InventoryEngine(
                        lab,
                        c,
                        rules,
                        path,
                        sessions,
                        mode if direct else m,
                        None,
                        sig,
                        mode,
                        key=k,
                        infos=info,
                        chunks=clusters,
                        expense=exp,
                        osc=osc,
                    )
                    dest = a.root / w / k / label / m
                    dest.mkdir(parents=True)
                    part, sig2, v = run_one(
                        e,
                        dest,
                        dict(window=w, scenario=s, method=m, design=k, book=label),
                    )
                    if direct:
                        sig = sig2
                    g[m].append(part)
                    checks.append(v)
                    del e
            for m in METHODS:
                meta = dict(window=w, scenario=s, method=m, design=k)
                r, net = combine(g[m], meta)
                rows.append(r)
                if w == "all" and m == "intraday":
                    yr, roll = periods(net, list(days))
                    for span, db in (("year", yr), ("rolling36", roll)):
                        for t, value in db.items():
                            profiles.append(
                                dict(
                                    scenario=s,
                                    design=k,
                                    span=span,
                                    period=t,
                                    total=value,
                                )
                            )
                if w in WINDOWS and k in ("drip", "idle"):
                    check(
                        abs(float(old[w, s, m, k]["end"]) - r["end"]) < 1e-5,
                        (w, s, m, k),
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
    check(len(checks) == 36 * (len(EXTRA) + len(CONTROLS)) + 30 * len(panels), "jobs")
    for name, data in (("accounts", rows), ("periods", profiles), ("checks", checks)):
        write(a.root / (name + ".csv"), data)
    root_hash(a.root)


if __name__ == "__main__":
    run(get_args())
