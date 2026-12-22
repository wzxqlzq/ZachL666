import numpy as np
from studies.portable_selection.experiments.screen import calculate, gates


def test_screen_uses_past_and_strict_boundaries():
    h = np.full(130, 102.0)
    low = np.full(130, 99.0)
    c = np.full(130, 100.0)
    h[120] = 150
    c[120] = 102
    q = calculate(h, low, c, np.full(130, 5e8), np.array([118, 119, 120]))
    f = gates(q)
    assert f["enough"].tolist() == [False, True, True]
    assert not f["amount"].any() and not f["band"][1] and np.isclose(q["atr"][1], 0.03)
    assert f["wait"].tolist() == [True, True, False]
    hi = h.copy()
    hi[121:] = 9999
    p = calculate(hi, low, c, np.full(130, 5e8), np.array([118, 119, 120]))
    for name in q:
        np.testing.assert_array_equal(q[name], p[name])
