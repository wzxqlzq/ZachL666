from studies.cn_rollsix.strategies.grid_inventory import Inventory, rung
from studies.cn_rollsix.strategies.grid_family import Info


def test_extrapolation():
    assert [rung(v) for v in (-2, 0, 0.5, 1, 4)] == [0, 0, 3, 6, 6]


def test_intraday_exit():
    f = Inventory("daytrade", 1e6, {})
    f.begin(Info(500, 500, 2, 500, 4, 510, 490, 500, 500, 490, 500), 0, "2024-01-01")
    b = f.grid(None)[0]
    f.filled(b, b.n, b.px, 5)
    s = f.proposals(5, 490, 492, 489, 100000, 100000, None)[0]
    assert s.action == "close_all" and s.d == -1 and s.n == b.n


def test_empty_first_rung_not_a_terminal_state():
    f = Inventory("infinite", 1e6, {})
    f.begin(Info(312, 311, 2, 310, 3, 330, 280, 310, 320, 300, 311), 0, "2017-01-03")
    orders = f.proposals(0, 312, 312, 312, 282900, 117000, None)
    assert [(o.d, o.px) for o in orders] == [(1, 308), (-1, 319)]
    assert all(o.n > 0 for o in orders)
