from types import SimpleNamespace as NS
import numpy as np
import pytest
from studies.cn_cross.strategies.funding import Budget, POLICY, RATES
from studies.cn_cross.validation.funding import weights
from studies.cn_cross.validation.funding_stats import scaled, stress, contrasts


def test_weights():
    assert weights([], 10000) == (0.0,) * 8
    a = weights([100.0, 200.0, 100.0, 100.0], 1000.0)
    assert a == pytest.approx((4, 0.5, 0.2, 0.4, 0.4, 0.8, 25 / 7, 7 / 25))
    assert a[4:] == weights([100.0, 200.0, 100.0, 100.0], 250.0)[4:]
    assert weights([250], 100)[6] == 1


def test_held_debt():
    cash = np.array([100, -200, -500, 200])
    r = np.array([0.01, 0.01, -0.04, 0.03])
    np.testing.assert_allclose(
        stress(r, cash, np.array([200, 200, 250, 250])),
        r - np.array([0, 0, 1.0, 2.0]) * (0.05 / 252),
    )
    np.testing.assert_allclose(stress(r, cash, np.full(4, 200), 0.0), r)
    assert scaled(r, 0.3)["vol"] == pytest.approx(0.3 * scaled(r)["vol"])
    assert scaled(r, 0.3)["sharpe"] == pytest.approx(scaled(r)["sharpe"])


@pytest.mark.parametrize(
    "mode,qty,stop", [("UP050", 1000, 17.0), ("FP050", 0, 17.0), ("late", 0, 16.0)]
)
def test_cash(mode, qty, stop):
    b = Budget.__new__(Budget)
    b.mode = mode
    b.credit = mode.startswith("U")
    b.a = NS(cash=-5000 if b.credit else 0)
    assert b.quote(NS(unit=1000, legs=[(20, 300)], n=2.0), 21.0, 16.0)[:2] == (
        qty,
        stop,
    )


def test_limits():
    b = Budget.__new__(Budget)
    b.mode = "cap20"
    b.credit = False
    b.a = NS(cash=50000, curve=[{"equity": 100000}])
    t = NS(unit=1000, legs=[(20, 300)], n=2.0)
    assert b.quote(t, 21.0, 16.0)[0] == 600
    assert b.quote(t, 70.0, 16.0)[0] == 0
    b.mode = "taper"
    for q in [700, 500, 200]:
        assert b.quote(t, 21.0, 16.0)[0] == q
        t.legs.append((21, q))


def test_grid():
    assert len(POLICY) == 30 and len(RATES) == 6
    assert all(m in POLICY and n in POLICY and m != n for m, n in contrasts())
