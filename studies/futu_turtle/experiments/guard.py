"""After 007 observed single-name exposure, compare caps with the same four-name limit."""

import argparse, json, sys, shutil, random
from pathlib import Path
from studies.manage import verify
from .market import BASE, SYMS, rows, save
from .opt_market import COMMON, EXTRA, prepare, tape, sha
from .opt_replay import simulate


def main():
    p = argparse.ArgumentParser()
    for key in ["data-dir", "extra-dir", "baseline", "output-dir"]:
        p.add_argument("--" + key, type=Path, required=True)
    a = p.parse_args()
    out = a.output_dir.resolve()
    prior = a.baseline.resolve()
    root = BASE.parents[1] / "results" / "futu_turtle"
    assert out.parent == root and out.name.isdecimal() and prior == root / "007"
    assert json.loads((out / "run.json").read_text())["references"] == verify(
        "futu_turtle"
    )
    assert a.data_dir.resolve() == root / "reference/us_v1"
    shutil.copytree(BASE, out / "code")
    save(
        out / "source.json",
        {
            str(f.relative_to(out / "code")): sha(f)
            for f in (out / "code").rglob("*")
            if f.is_file()
        },
    )
    allnames = SYMS + EXTRA
    data = prepare(a.data_dir, a.extra_dir, out)
    assert (out / "external_sha256.json").read_bytes() == (
        prior / "external_sha256.json"
    ).read_bytes()
    panel = tape(data, allnames, COMMON)
    rules = {
        key + "_" + name: dict(select=method, max_names=4, stock_cap=cap)
        for key, method in [("raw", "all"), ("leaders", "top4_20")]
        for name, cap in [("free", 10.0), ("100", 1.0), ("75", 0.75)]
    }
    save(
        out / "parameters.json",
        dict(rules=rules, args=sys.argv, syms=allnames, N=100, seed=20261222),
    )
    rows(
        out / "eligible.csv",
        [
            dict(
                date=d,
                **{s: f[i].momentum[20] for i, s in enumerate(allnames)},
                top4=" ".join(allnames[i] for i in sorted(allow["top4_20"])),
            )
            for d, f, allow, div, bars in panel
        ],
    )
    assert sha(out / "eligible.csv") == sha(prior / "eligible.csv")
    main = []
    tests = []
    perm = []
    for tag, rule in rules.items():
        r = simulate(panel, allnames, rule, folder=out / tag)
        main.append(dict(tag=tag, **r.metrics))
        if tag == "leaders_free":
            assert sha(prior / "rank20max4" / "orders.csv") == sha(
                out / tag / "orders.csv"
            )
        print(
            tag,
            *[round(r.metrics[k], 5) for k in ["total", "mdd", "sharpe", "y25", "y26"]],
            flush=True,
        )
    rows(out / "main.csv", main)

    def test(key, ts, syms, **kw):
        for tag, rule in rules.items():
            r = simulate(ts, syms, rule, **kw)
            tests.append(dict(tag=tag, test=key, **r.metrics))

    test("year26", panel, allnames, year=2026)
    test("slip10", panel, allnames, slip=10)
    test("rate6", panel, allnames, rate=0.06)
    test("delay", tape(data, allnames, COMMON, delay=True), allnames)
    test("stale", tape(data, allnames, COMMON, lag_day=True), allnames)
    test("reverse", tape(data, allnames[::-1], COMMON), allnames[::-1])
    for omit in allnames:
        group = [x for x in allnames if x != omit]
        test("omit_" + omit[3:], tape(data, group, COMMON), group)
    rows(out / "probes.csv", tests)
    rng = random.Random(20261222)
    for j in range(100):
        order = list(range(len(allnames)))
        rng.shuffle(order)
        for d, f, eligible, div, bars in panel:
            eligible["placebo"] = {order[i] for i in eligible["top4_20"]}
        for name in ["leaders_75", "leaders_100", "leaders_free"]:
            r = simulate(panel, allnames, rules[name] | dict(select="placebo"))
            perm.append(
                dict(
                    tag=name,
                    iteration=j,
                    permutation=" ".join(map(str, order)),
                    **r.metrics,
                )
            )
    rows(out / "permutations.csv", perm)
    print("PASS", len(main), len(tests), len(perm))


if __name__ == "__main__":
    main()
