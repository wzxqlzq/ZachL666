from studies.cn_rollsix.strategies.grid_family import (
    Family,
    Info,
    split,
    PLANS,
    CONTROLS,
)
from studies.cn_rollsix.strategies.grid_book import first_hit


def make(k):
    f = Family(k, 1000000)
    f.begin(Info(500, 500, 2, 500, 3, 510, 490, 500, 500, 490, 500), 0, "2024-02-01")
    return f


def test_inventory_weights():
    assert len(PLANS) - len(CONTROLS) == 30
    for w in ((1, 2, 3), (3, 2, 1), (1, 2, 4)):
        assert sum(split(6600, w, i) for i in range(3)) == 19800


def test_tradeability():
    one = [(1, 500, 505, 495)]
    assert first_hit(one, 495, 505, 1, 550, 450) is None
    assert first_hit(one, 495, 505, 0, 550, 450) == (1, 1, 495, True)
    assert first_hit(one, 496, 506, 1, 550, 450) == (1, 1, 496, False)
    assert first_hit([(1, 493, 496, 490)], 495, 510, 1, 550, 450)[2] == 493


def test_dividend_preserves_tranche():
    f = make("fixed")
    buy = f.grid(None)[0]
    f.filled(buy, buy.n, 495, 5)
    f.begin(f.q, 0.20, "2024-02-02")
    assert f.stack[0].price == 475
    assert f.grid(None)[0].px == 480
    assert f.grid(None)[1].px == 470
    assert f.start == 480


def test_number_of_clips():
    f = make("roll")
    for _ in range(3):
        o = next(o for o in f.grid(None) if o.d == 1)
        f.filled(o, o.n, o.px, 5.0)
    assert all(o.d < 0 for o in f.grid(None))
    for _ in range(3):
        o = next(o for o in f.grid(None) if o.d == -1)
        f.filled(o, o.n, o.px, 5.0)
    assert not f.stack and f.completed == 3 and f.cash_edge > 0


def test_one_sided():
    assert [o.d for o in make("long").grid(None)] == [1]
    assert [o.d for o in make("reverse").grid(None)] == [-1]
    assert not make("trend").signals(500, 520, 490, None)
    assert make("trend").signals(510, 511, 490, None)[0].d == 1
