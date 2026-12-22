from types import SimpleNamespace
import numpy as np
import pytest
from studies.portable_selection.experiments.transfer_replay import (
    levels,
    verify_order,
    MAIN,
    POOLS,
    MODES,
)
from studies.portable_selection.experiments.transfer_stats import (
    winner,
    classes,
    paired,
    screen,
    select,
    block,
    ranks,
)


def test_span():
    a = np.ones((90, 5))
    a[:, :4] = [10, 11, 9, 10]
    a[13, 1] = 12
    a[64, 3] = 13
    a[65:] = 55
    v = SimpleNamespace(px={"x": a}, events={"x": {}}, ix={"d1": 64, "d2": 65})
    assert levels(v, "x", 64, 55, 20, 2) == (12, 9, 2)
    assert levels(v, "x", 64, 45, 25, 1.75) == (11, 9, 1.75)
    v.events = {"x": {65: {"multiplier": 0.5}}}
    order = dict(symbol="x", signal="d1", day="d2", submitted=100, atr=1.0, risk=200)
    assert verify_order(v, order, 55, 20, 2)
    with pytest.raises(AssertionError):
        verify_order(v, order, 55, 20, 1.75)


def test_grid_and_paired():
    rng = np.random.default_rng(1000)
    first = np.r_[1.0, np.cumprod(1 + rng.normal(0.001, 0.015, 600))]
    second = first**0.8
    sample = {
        k: {(p, m): x for p in POOLS for m in MODES}
        for k, x in [(MAIN, first), ("a", second), ("b", second)]
    }
    assert classes(sample)["b"] == "a"
    assert all(abs(r["gap"]) < 1e-12 for r in paired(sample, ["a"], 20, 200))
    assert ranks([3, 3, 1]).tolist() == [1.5, 1.5, 3]
    valid = {
        "w": dict(valid=False, score=2),
        "b": dict(valid=True, score=1),
        "a": dict(valid=True, score=1),
    }
    assert winner(valid) == "a"
    assert screen(sample, "CSI")[MAIN]["score"] == screen(sample, "F300")[MAIN]["score"]


def test_past_only():
    days = [
        str(x)
        for x in np.arange(np.datetime64("2017-01-01"), np.datetime64("2026-09-25"))
    ]
    rs = np.random.default_rng(800)
    v = np.r_[1.0, (1 + rs.normal(0.001, 0.003, len(days))).cumprod()]
    z = v**0.88
    opts = {
        k: {(p, m): x for p in POOLS for m in MODES} for k, x in [(MAIN, v), ("alt", z)]
    }
    initial = select(opts, days)[:2]
    cutoff = block(days, 2021)[0] - 60
    z[cutoff + 1 :] *= 7
    assert select(opts, days)[:2] == initial
    assert initial[0]["train_last"] == days[cutoff - 1]
