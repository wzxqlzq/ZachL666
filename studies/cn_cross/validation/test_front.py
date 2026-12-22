"""Budget allocation, partial stops, and same-price capital controls."""

from math import fsum
import pytest
from studies.cn_cross.strategies.front import (
    policy,
    MODES,
    PRIMARY,
    Trade,
    Leg,
    apportion,
    size,
)


def test_main_grid():
    assert len(MODES) == len(set(MODES)) == 27
    assert len(PRIMARY) == 11
    for m in PRIMARY:
        p = policy(m)
        assert p["anchor"]
        assert fsum(p["risks"]) == pytest.approx(0.01)
        assert fsum(p["caps"]) == pytest.approx(0.20)
        assert len(p["caps"]) == len(p["risks"])
        assert p["layered"] == (m[0] == "L")
    assert policy("LH")["caps"] == pytest.approx([0.10, 0.05, 0.03, 0.02])
    assert policy("QUB")["risks"] == [0.0025] * 2
    assert policy("FLE")["risks"] == [0.005] * 4


def test_anchor():
    q, _, e, kind = size(policy("LK"), 0, 0.3, 50, 1e6, 2e6, 1e6)
    assert (q, e, kind) == (2400, 1e6, "fund")
    q, target, e, kind = size(policy("UB"), 1, 2.5, 50, 5001, 1e6, 2e6)
    assert (q, target, e, kind) == (0, 500, 1e6, "risk")
    assert size(policy("QLE"), 1, 0.2, 20, 1e6, 2e6, 1e6)[:3] == (5000, 5000, 2e6)


def test_rounding():
    assert apportion([10, 10, 10], 2) == [1, 1, 0]
    assert apportion([50, 0, 150], 3) == [1, 0, 2]


@pytest.mark.parametrize("layered,hits", [(True, [2]), (False, [0, 1, 2])])
def test_stops(layered, hits):
    t = Trade(
        "2019-01-02",
        10000.0,
        2.0,
        [Leg("d", 100, price, price - 4, 0) for price in [100, 101, 102]],
    )
    assert t.trigger(103, 98.0, 91, False, layered)[0] == hits
    assert t.trigger(103, 97.0, 98, False, layered)[0] == [0, 1, 2]
    assert t.trigger(113, 100.0, 91, True, layered)[0] == [0, 1, 2]


def test_ex_date():
    t = Trade(
        "d", 100000, 4, [Leg("d", 400, 90, 82, -100), Leg("d", 200, 96, 88, -100)]
    )
    t.update(0.5, 600, 850)
    assert t.blocked and [x.qty for x in t.layers] == [800, 400]
    assert fsum(x.net for x in t.layers) == pytest.approx(-191.5)
    assert [x.stop for x in t.layers] == [41.0, 44.0]
