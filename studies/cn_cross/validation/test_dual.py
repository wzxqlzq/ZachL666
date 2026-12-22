from datetime import date
from types import SimpleNamespace as NS
import pytest
from studies.cn_cross.strategies.dual import GRID, Dual, limit
from studies.cn_cross.strategies.pyramid import Ladder


@pytest.mark.parametrize("n,amount", [(2.0, 500), (5.0, 500), (6.0, 400), (10.0, 200)])
def test_switch(n, amount):
    assert limit(GRID["D"], 0, 1000000, 800000, 100.0, n, 0) == amount


def test_anchor():
    assert limit(GRID["equal"], 1, 2000000, 1000000, 100.0, 1.0, 200) == 500
    assert limit(GRID["equal"], 2, 1000000, 2000000, 100.0, 1.0, 200) == 500
    for name in ("equal", "single", "decay"):
        spec = GRID[name]
        assert sum(spec["risks"]) == pytest.approx(0.01)
        assert sum(spec["caps"]) == pytest.approx(0.20)
    assert limit(GRID["decay"], 2, 1000000, 1000000, 100.0, 1.0, 200) == 400
    assert limit(GRID["D20"], 3, 1000000, 800000, 100.0, 1.0, 1800) == 200
    assert limit(GRID["D20"], 3, 1000000, 800000, 100.0, 1.0, 2100) == 0


def test_more_than_first_request():
    b = Dual.__new__(Dual)
    b.mode = "D"
    b.policy = GRID["D"]
    b.credit = False
    b.a = NS(
        cash=1000000.0,
        curve=[{"equity": 2000000.0}],
        positions={
            "s": NS(
                stop=90, shares=100, entry_shares=100, entry_price=96.0, entry_fee=4.8
            )
        },
    )
    t = Ladder(date(2020, 1, 2), 3.0, 0.5, 800, 1000000.0, [(96.0, 100)])
    b.original = {"s": t}
    b.log = []
    b.pool = {"s"}
    b.waiting = {"s": (t.entry, 102.0, 96.0)}
    b.attempt(NS(date=lambda: date(2020, 1, 3)), {"s": NS(open_price=100.0)})
    assert b.log[0]["qty"] == 900 and t.unit == 800
    assert b.a.cash == pytest.approx(1e6 - 900 * 100 * 1.0005**2)
