import pytest
from studies.cn_rollsix.strategies.phase import POLICIES, direction, decayed_ask, speed


def test_allocations():
    for policy in POLICIES.values():
        rule = policy.setting
        assert sum(rule.weights) + rule.core == pytest.approx(1)
        if rule.weights:
            assert rule.weights[0] == pytest.approx(0.4 * (1 - rule.core))


def test_stage():
    with pytest.raises(ValueError):
        direction([3] * 29)
    assert [direction([3] * 20 + [x] * 10) for x in (2.8, 3, 3.2)] == [-1, 0, 1]
    assert speed(-1, 0.08, 4) == 2
    assert speed(0, 0.06, 4) == 2
    assert speed(1, 0.05, 4) == 1


def test_exit_stages():
    assert [decayed_ask(3, 4, 0.2, x) for x in (19, 20, 39, 40, 59, 60)] == [
        3.84,
        3.82,
        3.82,
        3.8,
        3.8,
        3,
    ]
    assert decayed_ask(4.012, 4, 0.2, 60) == 4.02
