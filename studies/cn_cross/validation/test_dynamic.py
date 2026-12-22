from studies.cn_cross.experiments.dynamic import grid, null, BOOKS, group
from studies.cn_cross.strategies.dynamic import distance, sell_lots, reductions
from studies.cn_cross.strategies.pursuit import Holding, Leg


def test_design():
    g = grid()
    assert len(g) == 108
    for k in BOOKS:
        assert group(g[null(k)]) == "base"
        assert sum(x["base"] == k for x in g.values()) == 36


def test_reduce():
    t = Holding(
        "d",
        100000,
        1,
        layers=[Leg("d", 2500, 10, 8, 0), Leg("e", 500, 11, 9.5, 0)],
        trail=9,
    )
    assert distance(t, 10) == 2750
    assert distance(t, 10, 500) == 2500
    assert distance(t, 8) == 0
    assert reductions({"s": t}, {"s": 10}, {}, 100000, 0.25, 0.01, False) == {
        "s": (3000, 700, 0)
    }
    assert reductions({"s": t}, {"s": 10}, {}, 100000, 0.25, 0.01, True) == {
        "s": (3000, 700, 1400)
    }
    assert not reductions(
        {"s": t}, {"s": 10}, {"s": ("e", [1], "layer")}, 100000, 0.25, 0.01, True
    )
    assert sell_lots(201, 322) == 322
    assert sell_lots(0, 221) == 0
    assert sell_lots(20, 221) == 100
