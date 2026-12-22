"""Check point-in-time factors, order sequence, entry alignment and closing trims."""

from types import SimpleNamespace
import numpy as np
import pytest

from studies.cn_cross.validation.adaptive_size import (
    _align,
    _indicators,
    _line,
    _order,
    _plan,
    _room,
    audit,
)
from studies.cn_cross.validation.front_audit import _Layer, _Trade


def _quotes():
    # Pre-split observations have twice the post-split quote. Include a
    # suspension on the split date and a future price jump which must not leak.
    px = {}
    events = {}
    for symbol, step in (("X", 1.0), ("A", -1.0), ("Y", 1.0), ("B", 0.0)):
        bars = np.zeros((23, 5))
        for i in range(21):
            close = 100 + step * i
            scale = 2.0 if i < 10 else 1.0
            bars[i + (i >= 10)] = [
                close * scale,
                (close + 0.5) * scale,
                (close - 0.5) * scale,
                close * scale,
                1,
            ]
        bars[22] = [300, 320, 200, 300, 1]
        px[symbol] = bars
        events[symbol] = {10: {"multiplier": ".5"}, 22: {"multiplier": ".1"}}
    return SimpleNamespace(px=px, events=events)


def test_price_history_skips_suspension_and_adjusts_before_split():
    v = _quotes()
    assert _indicators(v, "X", 21) == pytest.approx((1.5 / 120, 1.0))
    assert _indicators(v, "A", 21) == pytest.approx((1.5 / 80, -1.0))
    assert _indicators(v, "B", 21) == pytest.approx((0.01, 0.0))
    with pytest.raises(AssertionError):
        _indicators(v, "X", 20)


@pytest.mark.parametrize(
    "mode,rising,falling,flat",
    [
        ("F", 0.26, 0.26, 0.26),
        ("V", 0.285, 0.2725, 0.29),
        ("T", 0.29, 0.23, 0.24),
        ("B", 0.315, 0.2425, 0.27),
        ("W", 0.31, 0.26, 0.26),
    ],
)
def test_adaptive_lines(mode, rising, falling, flat):
    v = _quotes()
    assert [
        _line(v, s, 21, dict(mode=mode, ceiling=0.26)) for s in "XAB"
    ] == pytest.approx([rising, falling, flat])


def test_clip_and_first_lot_priority():
    v = _quotes()
    assert _line(v, "X", 21, dict(mode="B", ceiling=0.3)) == 0.32
    assert _line(v, "A", 21, dict(mode="T", ceiling=0.22)) == 0.20
    assert _order(v, "AYXB", 22, 1, dict(priority="trend")) == list("XYBA")
    assert _order(v, "AYXB", 22, 1, dict(priority="reverse")) == list("YXBA")
    assert _order(v, "AYXB", 22, 2, dict(priority="trend")) == list("ABXY")
    assert _order(v, "AYXB", 22, 2, dict(priority="reverse")) == list("ABXY")


def test_add_uses_raw_open_for_existing_shares_and_paid_price_for_new_shares():
    assert _align(500, 1e6, 0.22, 0.02, 1800, 100.0, 100.05) == 100
    # Just enough capital for 200 shares. Using slippage for the old
    # shares here would restrict the order to 100 shares.
    assert _align(500, 1_000_100, 0.22, 0.02, 1800, 100.0, 100.05) == 200
    assert _align(500, 1e6, 0.22, 0.0, 1800, 100.0, 100.05) == 300
    assert _align(500, 1e6, 0.22, 0.0, 1800, 123.0, 123.05) == 0
    assert _room(1e6, 0.025, 24500, 3, 200) == 100


def _ledger():
    days = [f"warm_{i}" for i in range(120)] + [f"2022-01-0{i}" for i in range(3, 7)]
    prices = np.tile([100.0, 101.25, 98.75, 100.0, 1.0], (124, 1))
    prices[121:] = [
        [100, 103, 100, 103, 1],
        [105, 114, 105, 113, 1],
        [106, 107, 104, 106, 1],
    ]
    v = SimpleNamespace(
        days=days,
        ix={d: i for i, d in enumerate(days)},
        px={"X": prices},
        events={"X": {}},
        levels=lambda s, i: (99.0, 95.0, 1.0),
    )
    p = dict(
        initial=1e6,
        risks=[0.01, 0.001],
        caps=[0.30, 0.02],
        stops=[2.0, 2.0],
        step=2.0,
        anchor=True,
        legacy=False,
        trail=0.12,
        layered=True,
        fee=0.0,
        slip=0.0,
        budget=0.02,
        active=False,
        ceiling=0.25,
        mode="V",
        gap=0.02,
    )
    # At 121 the previous line allows 2,300 shares. The next open's
    # unadjusted value blocks the add. At 122 the new line trims 300.
    tape = [
        dict(
            day=days[i],
            symbol="X",
            signal=days[i - 1],
            entry=days[121],
            layer=1,
            side=side,
            qty=q,
            price=prices[i, 0],
            fee=0.0,
            atr=1.0,
            stop=98.0,
            capital=1e6,
            reason=reason,
        )
        for i, q, side, reason in [
            (121, 2300, "BUY", "align"),
            (123, 300, "SELL", "cap"),
        ]
    ]
    ledger = []
    for i, (cash, shares, stop) in enumerate(
        [
            (1e6, 0, 0),
            (770000, 2300, 98),
            (770000, 2300, 100.32),
            (801800, 2000, 100.32),
        ],
        120,
    ):
        mv = shares * prices[i, 3]
        nav = mv + cash
        heat = (prices[i, 3] - stop) * shares
        ledger.append(
            dict(
                day=days[i],
                cash=cash,
                mv=mv,
                receivable=0.0,
                nav=nav,
                names=int(shares > 0),
                heat=heat / nav,
                peak=mv / nav,
            )
        )
    lines = [{}] + [
        {"X": 0.25 + 2 * (0.025 - amount / 20 / close)}
        for amount, close in [(50.5, 103), (59, 113), (65.5, 106)]
    ]
    return v, SimpleNamespace(
        p=p,
        pool=[{"X"}] * 124,
        daily=ledger,
        fills=tape,
        lines=lines,
        align_cuts=2,
        align_skips=1,
    )


def test_adaptive_audit():
    result = audit(*_ledger())
    assert result["trims"] == result["align_skips"] == 1
    assert result["align_cuts"] == 2 and result["budget_cuts"] == 0
    assert result["cap_checks"] == 3 and result["max_line_error"] < 1e-12


@pytest.mark.parametrize(
    "fault", ["line", "missing", "count", "skip", "gap", "trim", "budget"]
)
def test_adaptive_detects_faults(fault):
    v, b = _ledger()
    if fault == "line":
        b.lines[1]["X"] += 0.001
    elif fault == "missing":
        b.lines[3].clear()
    elif fault == "count":
        b.align_cuts -= 1
    elif fault == "skip":
        b.align_skips -= 1
    elif fault == "gap":
        b.p["gap"] = None
    elif fault == "trim":
        b.fills[1]["qty"] = 200
    else:
        b.p["budget"] = 0.0045
    with pytest.raises(AssertionError):
        audit(v, b)


def test_each_holding_uses_own_ceiling():
    held = {}
    for key in "XY":
        t = _Trade("1", 1e6, 2.0, mark=100.0, trail=88.0)
        t.live = {1: _Layer("1", 100.0, 2500, 96.0)}
        held[key] = t
    plan = _plan(held, {}, 1e6, dict(active=False, budget=0.0), dict(X=0.24, Y=0.26))
    assert plan == {"X": (2500, 300, 300)}
