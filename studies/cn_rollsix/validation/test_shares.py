import pytest
from datetime import time
from studies.cn_rollsix.strategies.shares import lots_for, parts, due, ask_pair


def test_maximum_lots():
    def fee(n, p):
        return max(5, n * p * 0.000084)

    assert lots_for(300, 3, fee) == 0
    assert lots_for(305, 3, fee) == 100
    assert lots_for(905, 3, fee) == 300
    assert lots_for(19_000, 6.34, fee) == 2900


def test_split():
    assert parts(314400) == dict(core=251600, r1=31400, r2=31400)
    for n in range(10000, 600000, 100):
        q = parts(n)
        assert sum(q.values()) == n and min(q.values()) > 0
        assert all(x % 100 == 0 for x in q.values())


@pytest.mark.parametrize("n", [1, 5, 20])
def test_expiry(n):
    assert not due(n - 1, n, time(13, 30))
    assert due(n - 1, n, time(14))
    assert due(n, n, time(10))
    assert not due(n + 20, 0, time(14))


def test_tick_rounding():
    assert ask_pair(3, 0.03, 3) == (3.03, 3.05)
    assert ask_pair(3, 0.03, 3.08) == (3.09, 3.09)


def test_reversal():
    from studies.cn_rollsix.strategies.share_checks import reversal

    assert reversal(3.03, 3.01, 3.0, 0.04)
    assert not reversal(3.02, 3.0, 3.0, 0.02)
    assert not reversal(3.04, 3.03, 3.0, 0.04)
