import numpy as np
from studies.cn_timesplit.experiments.lock import (
    groups,
    pick,
    pair,
    truncate,
    perf,
    summarize,
)
from studies.cn_timesplit.experiments.market import possible_breakout
from studies.cn_timesplit.experiments.run import specs


def test_no_year_overlap():
    d = ["2019-12-30", "2019-12-31", "2020-01-02", "2020-01-03"]
    x = np.array([100.0, 110.0, 107.0, 9.0, 400.0])
    y = x.copy()
    y[-2:] = 1
    assert summarize(truncate(d, {"k": [x, x]}, "2020")) == summarize(
        truncate(d, {"k": [y, y]}, "2020")
    )
    assert len(truncate(d, {"k": [x, x]}, "2021")["k"][0]) == 5


def test_choice():
    s = {
        k: dict(score=n, growth=0.1, worst=w)
        for k, n, w in [("safe", 0.5, 0.30), ("tie", 0.5, 0.30), ("bad", 1.3, 0.31)]
    }
    assert pick(s, list(s)) == ("safe", 2)
    assert pick(s, ["bad"]) == ("", 0)
    assert pair(
        [dict(sharpe=1, dd=0.2, cagr=0.14), dict(sharpe=1.4, dd=0.31, cagr=0.12)]
    ) == dict(score=1, growth=0.12, worst=0.31)


def test_catalog():
    keys = set(k for _, grp in groups().values() for k in grp)
    assert len(keys) == 791 and len(specs()) == 703 and set(specs()) <= keys


def test_cost_adjusted_return():
    a = perf(np.array([100.0, 120.0, 84.0, 95.0]))
    assert abs(a["dd"] - 0.3) < 1e-10 and abs(a["total"] + 0.05) < 1e-10


def test_highs():
    x = np.zeros((11, 5))
    x[:, 4] = 1
    x[:, 1] = x[:, 3] = [1, 2, 4, 3, 8, 1, 1, 4, 1, 1, 1]
    x[4, 4] = 0
    assert list(np.flatnonzero(possible_breakout(x, {}, 3))) == [7]
    assert list(np.flatnonzero(possible_breakout(x, {5: {}}, 3))) == [5, 6, 7]


def test_simultaneous_zero_and_nonzero():
    from studies.cn_timesplit.experiments.evaluate import paired

    a = np.random.default_rng(100).normal(size=300) * 0.01
    b = np.cumprod(1 + a)
    c = np.cumprod(1 + a + 0.0005)
    z = paired({"a": [b, b], "b": [b, c]}, [("b", "a")], reps=300)
    assert z["b", "a", "auction"]["high"] == 0.0
    assert z["b", "a", "guard02"]["delta"] > 0


def test_extra_cases_same_entry():
    from studies.cn_timesplit.experiments.base import mount
    from studies.cn_timesplit.experiments.appendix import designs
    from studies.cn_timesplit.strategies.steps import designs as original
    from studies.cn_timesplit.experiments.extended import overlap

    mount()
    cases = designs()
    primary = {**specs(), **original()}
    assert len(cases) == 548 and len(overlap()) == 23
    assert len({p["family"] for p in cases.values()}) == 14
    for k, q in overlap().items():
        assert cases[k]["pool"] == primary[q]["pool"]
        if "steps" in cases[k]:
            assert cases[k]["steps"] == primary[q]["steps"]
        else:
            assert cases[k]["kind"] == primary[q]["kind"] == "plain"
            assert cases[k]["initial"] == primary[q]["initial"]
    n = 0
    for k, p in cases.items():
        if k.startswith("split_") and "_G" in k:
            label, code = k.rsplit("_", 1)
            single = cases[label + "_N" + code[1::2]]
            for field in ["caps", "risks", "stops"]:
                assert p["steps"][field][0] == single["steps"][field][0]
            assert p["stop"] == p["steps"]["stops"][0]
            n += 1
    assert n == 384


def test_rank_after_ties():
    from studies.cn_timesplit.experiments.evaluate import ranks, correlation

    assert list(ranks([1, 3, 2, 2])) == [1, 4, 2.5, 2.5]
    assert correlation([1, 2, 3], [3, 2, 1]) == -1
    assert correlation([1, 2, 3], [1, 1, 1]) is None
