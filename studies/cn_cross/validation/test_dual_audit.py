"""Toy records for independent per-layer and execution checks."""

from types import SimpleNamespace

import numpy as np
import pytest
from studies.cn_cross.validation import dual_audit as audit


def policy(*, anchor=False, stock=0):
    return dict(risks=[0.005] * 4, caps=[0.05] * 4, anchor=anchor, stock=stock)


@pytest.mark.parametrize(
    "distance,expected,binding",
    [(1, 2500, "fund"), (2, 2500, "risk"), (4, 1200, "risk")],
)
def test_atr_switch(distance, expected, binding):
    qty = audit.ceiling(policy(), 0, 1e6, 1e6, 20, distance, 0)
    assert qty == expected
    row = audit.exposure(policy(), 0, 1e6, 1e6, 20, distance, qty, 0)
    assert row["binding"] == binding
    assert row["atrp"] == distance / 40
    assert row["natr"] == distance / 2
    assert row["ruse"] == qty * distance / 1e6
    assert row["fuse"] == qty * 20 / 1e6
    with pytest.raises(AssertionError):
        audit.exposure(policy(), 0, 1e6, 1e6, 20, distance, qty + 100, 0)


def test_anchor_limits():
    assert audit.ceiling(policy(), 1, 1e6, 2e6, 20, 1, 300) == 5000
    assert audit.ceiling(policy(anchor=True), 1, 1e6, 2e6, 20, 1, 300) == 2500
    assert audit.ceiling(policy(anchor=True), 1, 1e6, 5e5, 20, 1, 300) == 1200
    spec = policy(anchor=True, stock=0.2)
    assert audit.ceiling(spec, 3, 1e6, 2e6, 20, 1, 19_500) == 500
    assert audit.ceiling(spec, 3, 1e6, 2e6, 20, 1, 20_000) == 0
    with pytest.raises(AssertionError):
        audit.exposure(spec, 3, 1e6, 2e6, 20, 1, 600, 19_500)


def test_taper_recalculates_amount():
    spec = policy(anchor=True)
    spec["caps"] = [0.08, 0.06, 0.04, 0.02]
    spec["risks"] = [0.004, 0.003, 0.002, 0.001]
    assert [audit.ceiling(spec, j, 1e6, 2e6, 20, 1, 0) for j in range(4)] == [
        4000,
        3000,
        2000,
        1000,
    ]
    assert [audit.ceiling(spec, j, 1e6, 2e6, 20, 4, 0) for j in range(4)] == [
        1000,
        700,
        500,
        200,
    ]


@pytest.mark.parametrize(
    "cash,expected,reason",
    [(3000, 2400, "filled"), (500, 500, "filled"), (0, 0, "cash")],
)
def test_new_layer_can_exceed_first_request(cash, expected, reason):
    fill = 20 * 1.0005
    stop = fill - 1 if expected else 18
    x = dict(
        symbol="s",
        entry="d",
        unit=200,
        initial=100,
        layer=2,
        atr=0.5,
        last=19,
        old_stop=18,
        stop=stop,
        fill=fill,
        cash_qty=cash,
        risk_qty=2400,
        qty=expected,
        reason=reason,
        net_risk=((19 - stop) * 100 + expected * (fill - stop)) / 80_000,
    )
    args = ("s", "d", 20, 18, [(19, 100)], 1, 80_000, 200, True, False, 1e6, policy())
    assert audit.validate_order(x, *args) == stop
    with pytest.raises(AssertionError):
        audit.validate_order(dict(x, risk_qty=200), *args)


def test_zero_limit_takes_priority():
    x = dict(
        symbol="s",
        entry="d",
        unit=200,
        initial=100,
        layer=2,
        atr=0.5,
        last=19,
        old_stop=18,
        stop=18,
        fill=20 * 1.0005,
        cash_qty=0,
        risk_qty=0,
        qty=0,
        reason="limit",
    )
    args = (
        "s",
        "d",
        20,
        18,
        [(19, 100)],
        1,
        80_000,
        200,
        True,
        False,
        10_000,
        policy(),
    )
    assert audit.validate_order(x, *args) == 18


def test_adjusted_pending_order(monkeypatch, tmp_path):
    # Initial ATR is 1. A split halves the distance before the next open.
    z = dict(
        symbol="s",
        side="BUY",
        time="2025-02-05",
        equity=1e7,
        atr=1,
        channel=36,
        price=40,
        risk=50000,
        requested=25000,
        stop_distance=2,
    )
    fill = 20 * 1.0005
    qty = 24900
    o = dict(
        symbol="s",
        side="BUY",
        time="2025-02-06",
        signal_time=z["time"],
        open_price=20,
        requested=50000,
        filled=qty,
        fill_price=fill,
        commission=qty * fill * 0.0005,
        status="FILLED",
        reason="weight_limit",
    )
    rows = {"orders.csv": [o], "signals.csv": [z]}
    monkeypatch.setattr(audit, "read", lambda p: rows[p.name])
    v = SimpleNamespace(
        ix={z["time"]: 0, o["time"]: 1},
        events={"s": {1: {"multiplier": 0.5}}},
        px={"s": np.array([[39, 41, 38, 40, 1], [20, 21, 19, 20, 1]])},
        levels=lambda s, i: (36, 35, 1),
    )
    cash = 1e7 - qty * fill * 1.0005
    curve = [
        dict(time=z["time"], cash=1e7, equity=1e7, market_value=0, receivable=0),
        dict(
            time=o["time"],
            cash=cash,
            equity=cash + qty * 20,
            market_value=qty * 20,
            receivable=0,
        ),
    ]
    arg = (tmp_path, v, curve, [])
    buys, sells, orders, err = audit.verify_cash(*arg, risk_rate=0.005, spec=policy())
    assert len(buys) == orders == 1 and not sells and err < 1e-5
    o["requested"] = 25000
    with pytest.raises(AssertionError):
        audit.verify_cash(*arg, risk_rate=0.005, spec=policy())
