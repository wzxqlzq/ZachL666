"""Screening-aware paired uncertainty, calendar diagnostics and execution attribution."""

from bisect import bisect_left
import json
from pathlib import Path
import sys
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.validation.round1 import rows, save, same, START
from studies.cn_trade.strategies.round4 import CASES, SCENARIOS
from studies.manage import digest


def sr(x):
    return x.mean(axis=0) * np.sqrt(252) / x.std(axis=0, ddof=1)


def sample_scores(r, block, plan):
    # Same consecutive trading dates in every account. All paths have equal length.
    n = len(r)
    rng = np.random.default_rng(plan["seed"])
    sizes = np.array([block] * (n // block) + ([n % block] if n % block else []))
    idx = rng.integers(0, n, (plan["draws"], len(sizes)))

    def sums(x):
        levels = np.r_[0.0, np.cumsum(np.r_[x, x[:block]])]
        return (levels[idx + sizes] - levels[idx]).sum(axis=1)

    def score(x):
        s = sums(x)
        return s / n * np.sqrt(252) / np.sqrt((sums(x * x) - s * s / n) / (n - 1))

    return np.array([score(x) for x in r.T]).T


def deltas(r, indices, plan, block, tag):
    observed = sr(r)
    boot = sample_scores(r, block, plan)
    errors = boot - observed
    radius = np.quantile(np.ptp(errors, axis=1), 0.95)
    for k in CASES:
        for b in ("S0", "F10", "G3C"):
            if k == b:
                continue
            x, y = indices[k], indices[b]
            diff = observed[x] - observed[y]
            lo, hi = np.quantile(boot[:, x] - boot[:, y], [0.025, 0.975])
            yield dict(
                period=tag,
                block=block,
                case=k,
                control=b,
                diff=diff,
                lo=lo,
                hi=hi,
                adjusted_lo=diff - radius,
                adjusted_hi=diff + radius,
                paths=r.shape[1],
            )


def calendar_analysis(dates, paths, indices, old):
    omit = []
    annual = []
    selection = []
    for y in range(2017, 2027):
        i, j = [bisect_left(dates, str(x)) for x in (y, y + 1)]
        w = paths[i:j]
        yearly = sr(w)
        cum = np.prod(1 + w, axis=0) - 1
        nav = np.vstack((np.ones(w.shape[1]), np.cumprod(1 + w, axis=0)))
        dd = (nav / np.maximum.accumulate(nav, axis=0) - 1).min(axis=0)
        for k, col in indices.items():
            annual.append(
                dict(
                    case=k, year=y, total=cum[col], sharpe=yearly[col], drawdown=dd[col]
                )
            )
        for tag, start in (("all", 0), ("post", bisect_left(dates, "2022"))):
            if i < start:
                continue
            remain = np.vstack((paths[start:i], paths[j:]))
            scores = sr(remain)
            omit.append(
                dict(
                    period=tag,
                    exclude=y,
                    **{k: scores[col] for k, col in indices.items()},
                )
            )
        if y >= 2022:
            past = sr(paths[:i])
            winner = max(old, key=lambda k: past[old[k]])
            pos = old[winner]
            selection.append(
                dict(
                    year=y,
                    fit_end=dates[i - 1],
                    first=dates[i],
                    last=dates[j - 1],
                    winner=winner,
                    fit_sharpe=past[pos],
                    total=cum[pos],
                    sharpe=yearly[pos],
                    drawdown=dd[pos],
                    F10=cum[indices["F10"]],
                    S0=cum[indices["S0"]],
                    F10_sr=yearly[indices["F10"]],
                    S0_sr=yearly[indices["S0"]],
                )
            )
    return annual, omit, selection


def cost_check(run, dates, nav, accounts):
    # Diagnostic only. Apply additional charges to the same trades and daily weights.
    ix = {day: i for i, day in enumerate(dates)}
    for k in CASES:
        extra = np.zeros(len(dates))
        buys = {}
        for tag in ["base", "double"]:
            buys[tag] = set()
            for o in rows(run / f"accounts/{tag}/{k}/orders.csv"):
                if o["status"] != "FILLED":
                    continue
                day = o["time"][:10]
                buy = o["side"] == "BUY"
                if buy:
                    buys[tag].add((day, o["symbol"]))
                if tag != "base":
                    continue
                amount = float(o["open_price"]) * int(o["filled"])

                # Slippage is applied first, then commission on actual fill value.
                def charge(bps, buy=buy, amount=amount):
                    return amount * bps * (2 + (bps if buy else -bps))

                extra[ix[day]] += charge(0.001) - charge(0.0005)
        base = nav[k]
        changed = (np.diff(base) - extra) / base[:-1]
        for p, i in [("all", 0), ("post", bisect_left(dates, "2022"))]:
            f, g = [
                {o for o in buys[t] if o[0] >= dates[i]} for t in ["base", "double"]
            ]
            old, new = [accounts[t, k, p] for t in ["base", "double"]]
            assert len(f) == int(old["buys"]) and len(g) == int(new["buys"])
            fixed_ann = np.expm1(np.log1p(changed[i:]).mean() * 252)
            assert fixed_ann < float(old["annual"])
            yield dict(
                case=k,
                period=p,
                base=float(old["annual"]),
                same_weights=fixed_ann,
                rerun=float(new["annual"]),
                base_buys=len(f),
                double_buys=len(g),
                common=len(f & g),
                base_only=len(f - g),
                double_only=len(g - f),
            )


def main(run):
    check(run)
    plan = json.loads((run / "design.json").read_bytes())
    assert digest(run / "source/experiments/round4_plan.md") == plan["plan"]
    out = run / "metrics"
    accounts = {
        (r["scenario"], r["case"], r["period"]): r for r in rows(out / "accounts.csv")
    }
    data = rows(out / "daily.csv")
    dates = [r["day"] for r in data]
    paths = []
    mapping = {}
    registry = []

    def register(code, nav):
        key = nav.tobytes()
        if key not in mapping:
            mapping[key] = len(paths)
            paths.append(nav)
        registry.append(dict(strategy=code, path=mapping[key] + 1))
        return mapping[key]

    old = {}
    for period, expected in plan["previous_daily"].items():
        path = run / "prior" / (period + ".csv")
        assert digest(path) == expected
        prev = rows(path)
        assert [r["day"] for r in prev] == dates
        for name in prev[0]:
            if name == "day":
                continue
            index = register(
                period + "_" + name, np.array([START] + [float(r[name]) for r in prev])
            )
            if period == "005":
                old[name] = index
    assert len(old) == 41
    nav = {k: np.array([START] + [float(r["base_" + k]) for r in data]) for k in CASES}
    indices = {k: register(run.name + "_" + k, x) for k, x in nav.items()}
    assert all(old[k] == indices[k] for k in ("S0", "F10", "G3C", "A30_12"))
    levels = np.array(paths).T
    rates = np.diff(levels, axis=0) / levels[:-1]
    print(len(registry), "tested entries", len(paths), "unique paths")
    intervals = []
    for tag, i in [("all", 0), ("post", bisect_left(dates, "2022"))]:
        scores = sr(rates[i:])
        for k, j in indices.items():
            same(scores[j], float(accounts["base", k, tag]["sharpe"]))
        for block in plan["blocks"]:
            group = list(deltas(rates[i:], indices, plan, block, tag))
            intervals.extend(group)
            print(tag, block, "completed", flush=True)
    annual, omit, selection = calendar_analysis(dates, rates, indices, old)
    cost = list(cost_check(run, dates, nav, accounts))
    criteria = []
    for tag in SCENARIOS:
        for p in ("all", "post"):
            a, b = accounts[tag, "G3C", p], accounts[tag, "F10", p]
            diff = {
                f: float(a[f]) - float(b[f])
                for f in ("annual", "sharpe", "drawdown", "ratio")
            }
            passed = diff["sharpe"] > 0
            if tag == "base":
                passed = passed and diff["annual"] > 0 and diff["drawdown"] >= 0
            criteria.append(dict(scenario=tag, period=p, **diff, passed=passed))
    main_ci = next(
        r
        for r in intervals
        if r["period"] == "all"
        and r["case"] == "G3C"
        and r["control"] == "F10"
        and r["block"] == 60
    )
    print("Primary adjusted interval", main_ci["adjusted_lo"], main_ci["adjusted_hi"])
    print(
        "Passed decision rule",
        all(x["passed"] for x in criteria) and main_ci["adjusted_lo"] > 0,
    )
    for name, table in [
        ("screen", registry),
        ("intervals", intervals),
        ("annual", annual),
        ("omit", omit),
        ("selection", selection),
        ("cost", cost),
        ("criteria", criteria),
    ]:
        save(out / (name + ".csv"), table)
    snap(run, "validation/stability_round4.py")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
