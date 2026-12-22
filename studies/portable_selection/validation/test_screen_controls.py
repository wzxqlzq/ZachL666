import numpy as np
from studies.portable_selection.experiments.screen_match import match
from studies.portable_selection.experiments.screen_replay import form
from studies.portable_selection.experiments.screen import calculate, gates


def test_conditional_peer_means():
    x = np.array([1.0, -1.0, 3.0, 2.0, 5.0])
    member = np.array([True, False, False, True, True])
    y, covered = match(x, np.flatnonzero(member), ~member, np.array([1, 1, 1, 2, 3]))
    np.testing.assert_array_equal(covered, [True, False, False])
    assert y[0] == 1.0


def test_partial_lists_and_cold_start():
    days = list(map(str, range(498)))
    rows = [
        dict(universe="u", week=d, selected="" if int(d) < 52 else "a,b") for d in days
    ]
    pools = form(days, [{"b"}] * 498, rows, {"u": ("outside", "")})
    assert all(not names for names in pools["u"][:52])
    assert all(names == {"a"} for names in pools["u"][52:])


def test_floors_and_atr_bound():
    c = np.linspace(80.0, 110.0, 120)
    c[-1] = 109.5
    q = calculate(c + 2, c - 2, c, np.full(120, 5.01e8), np.array([119]))
    assert gates(q)["allgates"][0]
    for x in [0.03, 0.07]:
        assert not gates(dict(q, atr=np.array([x])))["allgates"][0]
    altered = c - 2
    altered[-8] = float(c[-50:].mean())
    assert not gates(
        calculate(c + 2, altered, c, np.full(120, 5.01e8), np.array([119]))
    )["floor"][0]
