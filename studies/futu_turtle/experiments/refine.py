"""Exploratory follow-up to 006. No change to the execution or original strategy."""

import argparse, json, random, math, shutil, sys, platform
from pathlib import Path
from studies.manage import verify
from .market import BASE, SYMS, save, rows
from .opt_market import EXTRA, COMMON, prepare, tape, sha
from .opt_replay import simulate, START
from .fees import fees
from .engine import stats


def equal(data, panel, syms, path):
    budget = START / len(syms)
    daily = []
    values = []
    qty = []
    cash = START
    orders = []
    cost = 0.0
    for d, f, allowed, div, bars in panel:
        if not qty:
            for i, s in enumerate(syms):
                assert bars[0][1] in data.hours[s]
                op = bars[0][4][i]
                price = op * 1.0005
                n = math.floor(budget / price)
                while n:
                    commission = sum(fees(d, n, n * price, "BUY").values())
                    if n * price + commission <= budget:
                        break
                    n -= 1
                assert n > 0
                qty.append(n)
                cash -= n * price + commission
                cost += commission
                orders.append(dict(symbol=s, qty=n, price=price, fees=commission))
        else:
            cash += sum(x * y for x, y in zip(div, qty))
        for j, t, end, source, op, cl, signals in bars:
            val = cash + sum(x * y for x, y in zip(cl, qty))
            values.append(val)
        daily.append(dict(date=d, equity=val, cash=cash))
    path.mkdir()
    rows(path / "daily.csv", daily)
    rows(path / "orders.csv", orders)
    s = stats([r["equity"] for r in daily], values, START)
    mid = [r["equity"] for r in daily if r["date"].year == 2025][-1]
    s.update(y25=mid / START - 1, y26=val / mid - 1, fees=cost)
    save(path / "summary.json", s)
    return s


def main():
    parser = argparse.ArgumentParser()
    for key in ["data-dir", "extra-dir", "output-dir", "baseline"]:
        parser.add_argument("--" + key, type=Path, required=True)
    a = parser.parse_args()
    out = a.output_dir.resolve()
    prev = a.baseline.resolve()
    root = BASE.parents[1] / "results" / "futu_turtle"
    assert out.parent == root and out.name.isdecimal() and prev == root / "006"
    assert a.data_dir.resolve() == root / "reference" / "us_v1"
    assert json.loads((out / "run.json").read_text())["references"] == verify(
        "futu_turtle"
    )
    assert (prev / "run.json").is_file()
    shutil.copytree(BASE, out / "code")
    save(
        out / "source.json",
        {
            str(f.relative_to(out / "code")): sha(f)
            for f in (out / "code").rglob("*")
            if f.is_file()
        },
    )
    universe = SYMS + EXTRA
    rules = {
        "original": {},
        "all14": {},
        "rank20": dict(select="top4_20"),
        "risk075": dict(select="top4_20", risk=0.0075),
        "risk05": dict(select="top4_20", risk=0.005),
        "once": dict(select="top4_20", once=True),
        "halfadd": dict(select="top4_20", add_ratio=0.5),
        "exit20": dict(select="top4_20", exit_window=20),
        "close": dict(select="top4_20", entry="close"),
        "top3": dict(select="top3"),
        "top5": dict(select="top5"),
        "bottom4": dict(select="bottom4"),
        "rank15": dict(select="top15d"),
        "rank25": dict(select="top25d"),
        "rank30": dict(select="top30d"),
        "weekly": dict(select="week"),
        "rank20max4": dict(select="top4_20", max_names=4),
        "rankhalf4": dict(select="top4_20", max_names=4, risk=0.005),
        "risk754": dict(select="top4_20", max_names=4, risk=0.0075),
        "all14risk075": dict(risk=0.0075),
        "all14risk05": dict(risk=0.005),
    }
    seed = 20261222
    N = 100
    save(
        out / "parameters.json",
        dict(
            rules=rules,
            syms=universe,
            seed=seed,
            N=N,
            args=sys.argv,
            python=platform.python_version(),
            from_run=prev,
            common_end=COMMON,
        ),
    )
    data = prepare(a.data_dir, a.extra_dir, out)
    assert (out / "external_sha256.json").read_bytes() == (
        prev / "external_sha256.json"
    ).read_bytes()

    def panel(syms, **kw):
        ts = tape(data, syms, COMMON, **kw)
        week = None
        for d, f, eligible, div, bars in ts:
            ranking = sorted(
                range(len(syms)), key=lambda i: (-f[i].momentum[20], syms[i])
            )
            assert set(ranking[:4]) == eligible["top4_20"]
            eligible.update(
                top3=set(ranking[:3]), top5=set(ranking[:5]), bottom4=set(ranking[-4:])
            )
            for n in (15, 25, 30):
                eligible["top" + str(n) + "d"] = set(
                    sorted(
                        range(len(syms)), key=lambda i: (-f[i].momentum[n], syms[i])
                    )[:4]
                )
            if week != d.isocalendar()[:2]:
                week = d.isocalendar()[:2]
                leaders = eligible["top4_20"]
            eligible["week"] = leaders
        return ts

    ts = panel(universe)
    rows(
        out / "eligible.csv",
        [
            dict(
                date=d,
                **{s: f[i].momentum[20] for i, s in enumerate(universe)},
                top4=" ".join(universe[i] for i in sorted(eligible["top4_20"])),
            )
            for d, f, eligible, div, bars in ts
        ],
    )
    eq = equal(data, ts, universe, out / "equal14")
    print("equal14", eq, flush=True)
    main = []
    tests = []
    for tag, rule in rules.items():
        syms = SYMS if tag == "original" else universe
        subset = panel(SYMS) if tag == "original" else ts
        x = simulate(subset, syms, rule, folder=out / tag)
        if tag in ("rank20", "all14", "original"):
            old = (
                prev
                / {
                    "rank20": "all14_leaders20",
                    "all14": "all14_all",
                    "original": "original_all",
                }[tag]
            )
            for name in ["orders.csv", "daily.csv"]:
                assert sha(old / name) == sha(out / tag / name)
        main.append(dict(tag=tag, **x.metrics))
        print(
            tag,
            *[round(x.metrics[k], 4) for k in ["total", "mdd", "sharpe", "y25", "y26"]],
            flush=True,
        )
    rows(out / "main.csv", main)

    def test(name, ts, syms, **kw):
        for tag in (
            "all14",
            "rank20",
            "risk075",
            "risk05",
            "rank20max4",
            "risk754",
            "all14risk075",
            "all14risk05",
        ):
            x = simulate(ts, syms, rules[tag], **kw)
            tests.append(dict(tag=tag, test=name, **x.metrics))

    test("year26", ts, universe, year=2026)
    test("slip10", ts, universe, slip=10)
    test("rate6", ts, universe, rate=0.06)
    test("delay", panel(universe, delay=True), universe)
    test("stale", panel(universe, lag_day=True), universe)
    test("reverse", panel(universe[::-1]), universe[::-1])
    print("stress done", flush=True)
    for symbol in universe:
        group = [s for s in universe if s != symbol]
        test("omit_" + symbol[3:], panel(group), group)
    rows(out / "probes.csv", tests)
    print("omissions done", flush=True)
    rng = random.Random(seed)
    perm = []
    for j in range(N):
        # Permute ticker identities once, never within a day. Exact same membership churn.
        order = list(range(len(universe)))
        rng.shuffle(order)
        for d, f, eligible, div, bars in ts:
            eligible["placebo"] = {order[i] for i in eligible["top4_20"]}
        for risk in [0.01, 0.0075]:
            result = simulate(ts, universe, dict(select="placebo", risk=risk))
            perm.append(
                dict(
                    iteration=j,
                    permutation=" ".join(map(str, order)),
                    risk=risk,
                    **result.metrics,
                )
            )
        if j % 20 == 19:
            print("placebo", j + 1, flush=True)
    rows(out / "permutations.csv", perm)
    print("PASS", len(main), len(tests), len(perm), flush=True)


if __name__ == "__main__":
    main()
