"""Check algebra and inherited policy semantics without reading the real accounts."""

import numpy as np
import pytest
from .retest import rules
from .paired import KEYS, policy
from .multi_compare import summarize, BOOT
from .metric_screen import calculate, route


@pytest.mark.parametrize("name", KEYS)
def test_exact_policies(name):
    code, p = rules(name)
    assert code == "B" and p == policy(name)
    assert route(name) == "single"


def test_no_silent_layers_or_low():
    for k in ("18A-25-TL", "030_P20_C20_A04", "027_B_NT00", "029_B_F10T12"):
        with pytest.raises(AssertionError):
            rules(k)
    assert route("027_BD_FST12") == "mixed"
    assert rules("030_S30_C00_A04")[1]["budget"] == 0.04
    assert rules("030_S30_C00_A04")[1]["ceiling"] == 0
    assert rules("029_B_FST11")[1]["legacy"]
    assert rules("30A-25-VL")[1]["gap"] == 0
    assert rules("30A-25-VR")[1]["gap"] is None


def test_shared_bootstrap():
    x = np.array([-0.06, 0.02, 0.02, 0.08, -0.02] * 40)
    y = np.array([-0.01, 0.03, 0.04, 0.05, 0.01] * 40)
    result = summarize(x[None, :], y)[0]
    observed = calculate(x, y)
    for k, value in zip(BOOT, result, strict=True):
        if k == "omega":
            assert value == pytest.approx(1.5)
        elif k == "mdd":
            assert value == pytest.approx(-observed["drawdown"])
        else:
            assert value == pytest.approx(observed[k])
