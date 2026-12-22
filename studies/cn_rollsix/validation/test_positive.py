import pytest
from studies.cn_rollsix.strategies.positive import ask_price, bid_price, size, tomorrow


def test_10000():
    def fee(n, p):
        return max(5, n * p * 0.000084) + n * p * 0.00051

    px = ask_price(4.0, 10000, 40005.4, 0, 0.01, fee)
    assert px == 4.05
    assert 9900 * px - fee(9900, px) >= 40005.4
    assert (px - 0.01) * 9900 - fee(9900, px - 0.01) < 40005.4


@pytest.mark.parametrize("n", [200, 4800, 10000, 34000, 60000])
def test_interest(n):
    def fee(n, px):
        return 5 + n * px * 0.001

    x = ask_price(3, n, n * 3 + 5, 0, 0, fee)
    y = ask_price(3, n, n * 3 + 5, n * 0.2, 0, fee)
    assert x > y
    assert y * (n - 100) - fee(n - 100, y) + n * 0.2 >= 3 * n + 5 - 1e-6


def test_overnight():
    def fee(n, p):
        return 5

    assert size(100000, 3, 0, fee) == 0
    assert size(100000, 3, 100, fee) == 200
    assert size(30004, 3, 9900, fee, True) == 0
    assert size(30005, 3, 9900, fee, True) == 10000
    assert size(30005, 3, 9800, fee, True) == 0
    assert bid_price(3, 0.04, 3) == 2.98
    assert bid_price(3, 0.04, 2.96) == 2.95


def test_net_tape():
    ledger = [dict(day=d) for d in "abcde"]
    tape = [
        dict(day=d, leg=t)
        for d, t in (
            ("a", "core"),
            ("b", "divb"),
            ("b", "add"),
            ("b", "old"),
            ("c", "add"),
            ("d", "old"),
            ("e", "add"),
        )
    ]
    assert tomorrow(ledger, tape) == {
        "b": ["core"],
        "c": ["divb"],
        "d": ["add"],
        "e": ["old"],
    }
