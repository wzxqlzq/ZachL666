"""Deterministic toy checks for the fill-ledger auditor, independent of market files."""

from types import SimpleNamespace

import numpy as np
import pytest

from studies.cn_cross.validation.front_audit import (
    _Layer,
    _Trade,
    _apportion,
    _ex,
    _exits,
    audit,
)


def _fixture():
    # First fill at 100.05; after closing at 104 a second unit buys at 106.053.
    # The next close breaches only the new stop. Last close breaches the original.
    s = "X"
    days = [f"warm_{i}" for i in range(120)] + [f"2022-01-0{d}" for d in range(3, 8)]
    bars = np.zeros((125, 5))
    bars[120:] = [
        [96, 100, 94, 99, 1],
        [100, 105, 100, 104, 1],
        [106, 106, 96, 96, 1],
        [96, 97, 87, 88, 1],
        [87, 90, 86, 89, 1],
    ]
    v = SimpleNamespace(
        days=days,
        ix={d: i for i, d in enumerate(days)},
        events={s: {}},
        px={s: bars},
        levels=lambda symbol, i: (98.0, 80.0, 5.0),
    )
    policy = dict(risks=[0.005, 0.005], caps=[0.1, 0.1], anchor=True, layered=True)
    pool = [{s} for _ in days]
    daily = []
    fills = []
    cash = 10_000_000.0
    held = 0
    for i, d in enumerate(days[120:], 120):
        if i > 120:
            buy = i <= 122
            q = 5000
            held += q if buy else -q
            px = float(bars[i, 0]) * (1.0005 if buy else 0.9995)
            fee = q * px * 0.0005
            cash += (-1 if buy else 1) * q * px - fee
            fills.append(
                dict(
                    day=d,
                    signal=days[i - 1],
                    symbol=s,
                    entry=days[121],
                    layer=1 if i in (121, 124) else 2,
                    qty=q,
                    price=px,
                    atr=5.0,
                    stop=px - 10,
                    fee=fee,
                    side="BUY" if buy else "SELL",
                )
            )
        mv = held * float(bars[i, 3])
        nav = mv + cash
        daily.append(
            dict(
                day=d,
                mv=mv,
                cash=cash,
                nav=nav,
                receivable=0.0,
                names=int(held > 0),
                effective=float(held > 0),
                largest=mv / nav,
            )
        )
    return v, "C", policy, pool, daily, fills


def test_account():
    result = audit(*_fixture())
    assert result["partials"] == 1
    assert result["days"] == 5
    assert result["buys"] == result["sells"] == 2
    assert result["peak_error"] < 1e-5
    assert result["max_risk"] == pytest.approx(0.005)


@pytest.mark.parametrize(
    "case",
    [
        "quantity",
        "day",
        "skip",
        "extra",
        "commission",
        "equity",
        "pool",
        "exit",
        "slip",
        "unified",
        "line",
    ],
)
def test_tampered(case):
    v, k, p, pool, daily, fills = _fixture()
    if case == "quantity":
        fills[1]["qty"] = 5100
    elif case == "day":
        fills[0]["signal"] = fills[0]["day"]
    elif case == "skip":
        del fills[2]
    elif case == "extra":
        fills.append(fills[-1])
    elif case == "commission":
        fills[1]["fee"] += 0.01
    elif case == "equity":
        daily[-1]["nav"] += 0.01
    elif case == "pool":
        pool[122].clear()
    elif case == "exit":
        fills[2]["layer"] = 1
    elif case == "slip":
        fills[1]["price"] += 0.01
    elif case == "unified":
        p["layered"] = False
    else:
        fills[1]["stop"] -= 1
    with pytest.raises(AssertionError):
        audit(v, k, p, pool, daily, fills)


def _position():
    return _Trade(
        "2021-01-01",
        1e7,
        5.0,
        live={
            1: _Layer("2021-01-01", 100.0, 100, 90.0),
            2: _Layer("2021-01-05", 110.0, 100, 100.0),
        },
        common=100.0,
        peak=114.0,
        trail=102.6,
        mark=105.0,
    )


def test_rounding():
    assert _apportion({2: 100, 1: 100}, 1) == {1: 1, 2: 0}
    assert _apportion({2: 300, 1: 100}, 7) == {1: 2, 2: 5}
    pos = _position()
    event = dict(
        cash="0.1",
        rights="0",
        bonus=".005",
        transfer="0",
        multiplier="0.99",
        listing="2021-02-25",
    )
    assert _ex(pos, event) == 20.0
    assert pos.live[1].qty == 101 and pos.live[2].qty == 100
    assert pos.live[1].stop == 89.1
    assert pos.mark == 103.95
    assert pos.blocked and pos.unlock == "2021-02-25"


@pytest.mark.parametrize(
    "trail,layered,close,low,expected",
    [
        (False, True, 100, 99, {2}),
        (False, False, 100, 99, {1, 2}),
        (True, True, 100, 99, {1, 2}),
        (False, True, 90, 89, {1, 2}),
        (False, True, 95, 96, {1, 2}),
        (False, True, 101, 101, set()),
        (True, True, 102.6, 0, {1, 2}),
    ],
)
def test_order_of_exits(trail, layered, close, low, expected):
    assert _exits(_position(), 110.0, close, low, trail, layered) == expected
