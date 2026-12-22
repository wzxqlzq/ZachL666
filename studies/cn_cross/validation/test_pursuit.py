from studies.cn_cross.strategies.pursuit import PLANS, portfolios, size, Holding, Leg


def test_scope():
    assert len(PLANS) == 62 and len(portfolios()) == 242
    for parts in portfolios().values():
        assert len(set(k for k, m in parts)) == len(parts)
        for k, m in parts:
            p = PLANS[m]
            assert sum(p["risks"]) <= 0.010000001
            assert len(p["caps"]) == len(p["stops"]) == len(p["risks"])
            assert (k in "BDF") and (p["trail"] in (0, 0.08, 0.1, 0.12, 0.15))


def test_risk_sizing():
    assert size(PLANS["FS"], 0, 1.0, 10.0, 1.0e7, 4.0e6, 1.0e7)[:2] == (50000, 50000)
    assert size(PLANS["N"], 0, 1.0, 10.0, 1.0e7, 4.0e6, 1.0e7)[:2] == (15000, 15000)
    assert (
        size(dict(PLANS["N"], fee=0.001), 0, 1.0, 10.0, 10007, 4.0e6, 1.0e7)[0] == 900
    )
    assert size(PLANS["N"], 0, 1.0, 10.0, 10007, 4.0e6, 1.0e7)[0] == 1000


def test_exit_distance():
    t = Holding("2021-01-01", 1.0e7, 1.0, draw=0.08)
    t.layers = [Leg("2021-01-01", 100, 10.0, 8.0, -1000)]
    assert t.trigger(10, 9.21, 8, True, True)[0] == []
    assert t.trigger(10, 9.19, 8, True, True)[0] == [0]
    assert t.trigger(10, 9.19, 8, False, True)[0] == []
