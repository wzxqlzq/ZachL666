from studies.cn_rollsix.strategies.atr_revert import confirm, sell_action
from studies.cn_rollsix.experiments.atr_paths import trace, ceil


def test_entry_is_not_penetration_price():
    seq = [(0, 1010, (499, 495, 501, 500), 0)]
    r = trace(seq, 496, 1, 500)
    assert r["entry"] == 496 and r["initial"] == 1 and r["mae"] == 1 and r["hit"]
    assert trace(seq, 496, 0, 500)["initial"] == 0


def test_gap_and_ex_date():
    seq = [(0, 1010, (493, 495, 491, 494), 0), (1, 935, (478, 480, 474, 479), 20.5)]
    r = trace(seq, 496, 1, 500)
    assert r["entry"] == 493 and r["initial"] == 0 and r["mae"] == 2
    assert r["touched"] and not r["hit"]
    assert trace(seq, 496, 0, 500)["wait"] == 1


def test_prior_high_does_not_exit():
    assert not trace([(0, 1010, (499, 501, 496, 498), 0)], 496, 0, 500)["touched"]
    assert not trace([(0, 1435, (490, 501, 485, 498), 0)], 496, 0, 500)
    assert ceil(1.00000000001) == 1 and ceil(1.01) == 2


def test_confirmation():
    assert confirm(495, 496, 497, 500) == 498
    assert confirm(496, 496, 497, 500) is None
    assert confirm(495, 496, 500, 500) is None
    assert confirm(495, 496, 499, 500) == 499


def test_stop_ambiguity():
    assert sell_action(498, 501, 495, 500, 495, 1) == ("trigger", None)
    assert sell_action(501, 501, 495, 500, 495, 1) == ("target", 501)
    assert sell_action(499, 500, 497, 500, 495, 1) == ("wait", None)
    assert sell_action(499, 500, 497, 500, 495, 0) == ("target", 500)
