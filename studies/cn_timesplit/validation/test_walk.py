from types import SimpleNamespace
import numpy as np
from studies.cn_timesplit.experiments.walk import choose, limits, catalog
from studies.cn_timesplit.experiments.base import ROOT
from studies.cn_timesplit.experiments.regimes import stats
from studies.cn_timesplit.experiments.forward import risk_multiplier, stream, path


def test_catalog():
    j = catalog(ROOT / "025")
    assert (
        len(j) == 27
        and j["A"]["pool"] == "CSI_n8"
        and j["B"]["policy"]["caps"] == [0.18]
    )
    assert j["C"]["stop"] == 3 and j["C"]["policy"]["risks"] == [0.0035]
    for k, v in j.items():
        src = j[k[0]]
        a, b = v["policy"], src["policy"]
        n = sum(a[x] != b[x] for x in a) + int(src["stop"] != v["stop"])
        assert n == int(len(k) > 1)


def test_tight_filter_and_local_median():
    scores = {
        k: dict(worst=0.31, score=0.4, growth=0.10) for k in catalog(ROOT / "025")
    }
    assert not any(choose(scores)[0].values())
    scores["C"].update(score=2.0, worst=0.30)
    for k, d in scores.items():
        if k.startswith("B"):
            d.update(score=1.0, worst=0.20)
    scores["A_stop_lo"].update(score=2.4, worst=0.299)
    assert choose(scores)[0] == dict(center="C", median="B", local="A_stop_lo")
    assert limits(
        ["2010-12-31", "2011-01-02", "2015-12-31", "2016-01-04"], 2011, 2015
    ) == ("2011-01-02", "2015-12-31")


def test_prior_data_only():
    n = 401
    d = [str(i) for i in range(1000, 1000 + n)]
    p = np.exp(np.cumsum(np.random.default_rng(19).normal(size=n) * 0.01))
    c = np.full(n, 300)
    a = np.full(n, 155)
    z = stats(d, p, c, a, d[300])
    p[350:] *= 3
    a[350:] = 0
    after = stats(d, p, c, a, d[300])
    assert z[:51] == after[:51] and z[51] != after[51] and z[50]["asof"] == d[349]


def test_entry_decision():
    flags = dict(bad=1, vol=0, trend=1, breadth=1)
    assert risk_multiplier("bad", flags) == 0.5 and risk_multiplier("vol", flags) == 1.0
    assert risk_multiplier("pause", flags) == 0.0
    d = ["2020-12-31", "2021-01-04", "2021-01-05"]
    p = path(
        "center__bad",
        {"2020": {"chosen": {"center": "C"}}, "2021": {"chosen": {"center": "A"}}},
        {t: flags for t in d},
        d,
    )
    assert p == [("C", 0.5), ("A", 0.5), ("A", 0.5)]
    m = SimpleNamespace(
        cal=d,
        v=SimpleNamespace(),
        pools={"CSI_ref": "ten", "CSI_n8": "eight"},
        level=lambda *args: (2, 1, 4),
        ready={55: {}},
    )
    b = SimpleNamespace(buys={}, trades={"legacy": 123})
    g = stream(m, b, p, catalog(ROOT / "025"))
    assert next(g) == d[0] and m.v.levels("x", 1)[-1] == 6 and b.pool == "ten"
    b.buys["old"] = 1
    assert (
        next(g) == d[1]
        and not b.buys
        and m.v.levels("x", 2)[-1] == 4
        and b.pool == "eight"
    )
    assert b.trades == {"legacy": 123} and b.p["risks"] == [0.005]
    b.buys["new"] = 1
    assert next(g) == d[2] and b.buys
