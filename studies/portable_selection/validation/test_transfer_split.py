import numpy as np
from studies.portable_selection.experiments.transfer_split import aggregate, prepare
from studies.portable_selection.experiments.transfer_stats import value


def test_join_drawdown_at_calendar_gap():
    rng = np.random.default_rng(2026)
    r = rng.normal(0.0001, 0.025, (200, 2, 2))
    p = np.concatenate((np.ones_like(r[:1]), (1 + r).cumprod(0)))
    days = [str(2017 + t // 50) for t in range(200)]
    stats = prepare(p, days)
    sh, dd = aggregate(stats, [2017, 2019, 2020])
    kept = np.r_[0:50, 100:200]
    for i in range(2):
        a = [value(np.r_[1.0, (1 + r[kept, i, k]).cumprod()]) for k in range(2)]
        np.testing.assert_allclose(sh[i], min(x["sharpe"] for x in a))
        np.testing.assert_allclose(dd[i], max(x["mdd"] for x in a))
