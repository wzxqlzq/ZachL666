from studies.cn_trade.strategies.round14 import budget, terms, size


def test_decode():
    assert terms("G000000") == (0.12, 0.02, 0.0035, 0.001, 2, 1)
    assert terms("G111101") == (0.18, 0.05, 0.0075, 0.0025, 2, 2)
    assert terms("G101110") == (0.18, 0.02, 0.0075, 0.0025, 3, 1)
    assert terms("LB") == (0.15, 0.05, 0.0075, 0.0025, 2, 2)
    assert budget("D31", 1) == (0.0075, 0.18, 3, 2)
    assert budget("D31", 2) == (0.0025, 0.05, 1, 2)


def test_uncapped():
    assert size("G111101", 1, 1e6, 2e6, 0.1, 10, 1e6, 99900)["shares"] == 18000
    assert size("G111101", 2, 2e6, 1e6, 0.1, 10, 1e6, 100)["shares"] == 5000
    assert size("G111101", 1, 1e6, 2e6, 0.1, 10, 1e6, 100)["shares"] == 100
    assert size("G111101", 2, 2e6, 1e6, 0.1, 10, 50024, 100)["shares"] == 4900


def test_sizing_and_stop():
    def q(code, i):
        return size(code, i, 1e6, 1e6, 1, 10, 1e6, 50000)["shares"]

    assert q("G111101", 1) == q("D32", 1) == 3700
    assert q("G111111", 1) == 2500
    assert q("G111100", 2) == 2500
    assert q("G111101", 2) == q("D21", 2) == 1200
