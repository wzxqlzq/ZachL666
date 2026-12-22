"""Synthetic, hand-checked dynamic holdings and an independent trim oracle."""

from types import SimpleNamespace
import numpy as np
import pytest

from studies.cn_cross.validation.front_audit import _Layer, _Trade
from studies.cn_cross.validation.dynamic_size import _plan, _scale, _room, audit


def _sample():
    days = [f"warm_{i}" for i in range(120)] + [f"2022-01-0{i}" for i in range(3, 9)]
    px = np.zeros((126, 5))
    px[120:] = [
        [75, 77, 74, 76, 1],
        [80, 90, 80, 90, 1],
        [90, 91, 89, 90, 1],
        [90, 91, 87, 90, 1],
        [89, 89, 87, 89, 1],
        [89, 90, 88, 89, 1],
    ]
    event = dict(
        payment=days[125],
        cash="1",
        bonus="0",
        transfer="0",
        rights="0",
        listing="",
        multiplier=str(89 / 90),
    )
    v = SimpleNamespace(
        days=days,
        ix={d: i for i, d in enumerate(days)},
        px={"X": px},
        events={"X": {124: event}},
        levels=lambda s, i: (75.0, 69.0, 3.0),
    )
    p = dict(
        initial=1e6,
        risks=[0.006, 0.002],
        caps=[0.22, 0.02],
        stops=[2.0, 2.0],
        step=2.0,
        anchor=True,
        legacy=False,
        trail=0.12,
        layered=True,
        fee=0.0,
        slip=0.0,
        budget=0.0114,
        active=False,
        ceiling=0.095,
    )
    # At day 122, 11,514 allowed minus 10,800 used covers just one lot.
    # At the close, 1,100 shares exceed 9.5%. Retain 800 (target 7.5%).
    trades = [
        (121, 1, 1000, "BUY", "risk"),
        (122, 2, 100, "BUY", "budget"),
        (123, 2, 100, "SELL", "cap"),
        (123, 1, 200, "SELL", "cap"),
    ]
    tape = [
        dict(
            day=days[i],
            symbol="X",
            signal=days[i - 1],
            entry=days[121],
            layer=j,
            side=side,
            qty=q,
            price=px[i, 0],
            fee=0.0,
            atr=3.0,
            stop=74.0 if j == 1 else 84.0,
            capital=1e6,
            reason=reason,
        )
        for i, j, q, side, reason in trades
    ]
    ledger = []
    for i, (cash, shares, due, heat) in enumerate(
        [
            (1e6, 0, 0, 0),
            (920000, 1000, 0, 10800),
            (911000, 1100, 0, 10520),
            (938000, 800, 0, 7936),
            (938000, 800, 800, (89 - 91 * 0.88 * 89 / 90) * 800),
            (938800, 800, 0, (89 - 90 * 0.88) * 800),
        ],
        120,
    ):
        mv = shares * px[i, 3]
        nav = mv + cash + due
        ledger.append(
            dict(
                day=days[i],
                cash=cash,
                mv=mv,
                receivable=due,
                nav=nav,
                names=int(shares > 0),
                heat=heat / nav,
                peak=mv / nav,
            )
        )
    return v, SimpleNamespace(p=p, pool=[{"X"}] * 126, daily=ledger, fills=tape)


def test_combined_limits_and_delayed_payment():
    result = audit(*_sample())
    assert result["trims"] == 2
    assert result["actions"] == result["budget_cuts"] == 1
    assert result["max_error"] < 1e-6
    assert result["max_buy_heat"] == pytest.approx(11400 / 1010000)


@pytest.mark.parametrize(
    "fault",
    [
        "cash",
        "receivable",
        "heat",
        "peak",
        "qty",
        "reverse",
        "cap",
        "budget",
        "missing",
    ],
)
def test_corruption(fault):
    v, b = _sample()
    if fault in ("cash", "receivable", "heat", "peak"):
        b.daily[4][fault] += 0.01
    elif fault == "qty":
        b.fills[1]["qty"] = 200
    elif fault == "reverse":
        b.fills[-2:] = b.fills[-2:][::-1]
    elif fault == "cap":
        b.p["ceiling"] = 0.11
    elif fault == "budget":
        b.p["budget"] = 0.0
    else:
        b.fills.pop()
    with pytest.raises(AssertionError):
        audit(v, b)


def test_active_keeps_risk_from_unsold_layer_and_respects_lifo():
    a = _Trade("1", 1e6, 3.0, mark=100.0, trail=86.0)
    a.live = {1: _Layer("1", 98.0, 2000, 90.0), 2: _Layer("2", 100.0, 300, 94.0)}
    b = _Trade("2", 1e6, 3.0, mark=100.0, trail=86.0)
    b.live = {1: _Layer("2", 100.0, 1000, 90.0), 2: _Layer("3", 109.0, 300, 103.0)}
    # A trims 500 shares to 18% by weight. B is selling its second layer.
    # Remaining risk is 18,000 + 10,000. At 2.5% the active target is
    # 22,500, leaving 12,500 for A after reserving 10,000 for B.
    p = dict(ceiling=0.2, active=True, budget=0.025)
    plan = _plan({"A": a, "B": b}, {"B": ("4", {2})}, 1e6, p)
    assert plan == {"A": (2300, 500, 1100)}
    assert _scale(500, 2300, 2530) == 600
    assert _scale(1100, 2300, 2530) == 1300
    assert _room(1e6, 0.025, 26000, 6, 200) == 0
    assert _room(1e6, 0.0, 26000, 6, 200) == 200
