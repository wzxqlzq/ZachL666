from studies.cn_trade.strategies.round13 import SCHEMES, WEIGHTS, budget, size


def test_schedule():
    assert " ".join(SCHEMES) == "UE LE UT LT UH LH UK LK UB LB US"
    for scheme in SCHEMES:
        assert sum(WEIGHTS[scheme[1]]) == 20
        caps = [budget(scheme, i + 1) for i in range(len(WEIGHTS[scheme[1]]))]
        assert round(sum(x for x, _ in caps), 10) == 0.01
        assert round(sum(y for _, y in caps), 10) == 0.20


def test_smaller_equity():
    for e, p in ((1e6, 2e6), (2e6, 1e6)):
        assert size("UH", 1, e, p, 0.2, 10, 2e6, 20000)["shares"] == 10000
        assert size("LH", 2, e, p, 0.2, 10, 2e6, 100)["shares"] == 5000
        assert size("LK", 1, e, p, 0.5, 10, 2e6, 20000)["shares"] == 6000


def test_first_only():
    assert size("LB", 1, 1e6, 1e6, 0.2, 10, 1e6, 100)["shares"] == 100
    assert size("LB", 2, 1e6, 1e6, 0.2, 10, 1e6, 100)["shares"] == 5000


def test_no_roll():
    assert size("UT", 3, 1e6, 1e6, 0.01, 10, 40020, 100)["shares"] == 4000
    assert size("UT", 3, 1e6, 1e6, 0.01, 10, 40019, 100)["shares"] == 3900
    assert size("LT", 4, 1e6, 1e6, 0.01, 10, 1e6, 100)["shares"] == 2000
