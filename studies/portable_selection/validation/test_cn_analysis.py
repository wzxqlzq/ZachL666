import numpy as np
from studies.portable_selection.experiments.cn_analysis import metrics, resample
from studies.portable_selection.experiments.cn_complete import supplement


def test_levels_and_pairing():
    a = np.array([10, 8, 12, 9, 10.0])
    r = metrics(a)
    assert r["peak"] == 2 and r["valley"] == 3 and r["mdd"] == 0.25 and r["cagr"] == 0.0
    for q in resample(np.stack([a, 2 * a], 1), 3, 30):
        np.testing.assert_allclose(q[:, 0], q[:, 1])


def test_supplement_basis():
    c = dict(
        symbol="002147.SZSE",
        ex="2017-09-18",
        prior=17.39,
        pc=12.99,
        multiplier=12.99 / 17.39,
    )
    d = dict(
        symbol="CN:SZSE:002147",
        bonus=[["2017-09-12", "0", "3", "5", "实施", c["ex"], "2017-09-15", "--"]],
    )
    e = supplement(c, d)
    assert e["transfer"] == "0.3" and e["cash"] == "0.5"
    assert supplement(dict(c, pc=13.1), d) is None
