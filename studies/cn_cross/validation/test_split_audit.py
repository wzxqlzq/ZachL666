"""Small fill ledgers with independent limits, asymmetric stops and synthetic errors."""

from types import SimpleNamespace

import numpy as np
import pytest

from studies.cn_cross.validation.split_audit import _ticket, audit


def _plan():
    return dict(
        risks=[0.0075, 0.0025],
        caps=[0.18, 0.05],
        stops=[3.0, 1.0],
        anchor=True,
        layered=True,
    )


def _ledger(*, unified=False, fixed=False, single=False):
    days = [f"warm_{i}" for i in range(120)] + [f"2022-01-0{d}" for d in range(3, 8)]
    bars = np.zeros((125, 5))
    bars[120:] = [
        [96, 100, 94, 99, 1],
        [100, 105, 100, 104, 1],
        [106, 107, 98, 100, 1],
        [96, 97, 80, 84, 1],
        [83, 89, 80, 83, 1],
    ]
    v = SimpleNamespace(
        days=days,
        ix={d: i for i, d in enumerate(days)},
        px={"X": bars},
        events={"X": {}},
        ready={"X": np.ones(len(days), dtype=bool)},
        levels=lambda s, i: (98.0, 78.0, 5.0),
    )
    plan = _plan()
    plan["layered"] = not unified
    if fixed:
        plan["sizing"] = [2.0, 2.0]
    if single:
        for key in ("stops", "caps", "risks"):
            plan[key] = plan[key][:1]
    # Limit on the first layer is risk. A 1N stop on the second layer allows
    # 5,000 shares by risk, but 5% of original equity only covers 4,700.
    first, second = (7500, 2500) if fixed else (5000, 4700)
    legs = {1: (first, 100 * 1.0005 - 15), 2: (second, 106 * 1.0005 - 5)}
    sale_day = 123 if unified else 124
    trades = {121: [(1, True)], sale_day: [(1, False)]}
    if not single:
        trades[122] = [(2, True)]
        trades.setdefault(123, []).append((2, False))
    cash = 10_000_000.0
    held = 0
    daily = []
    fills = []
    for i, d in enumerate(days[120:], 120):
        for layer, buy in trades.get(i, []):
            q, stop = legs[layer]
            px = float(bars[i, 0]) * (1.0005 if buy else 0.9995)
            fee = q * px * 0.0005
            cash += (-q if buy else q) * px - fee
            held += q if buy else -q
            fills.append(
                dict(
                    day=d,
                    symbol="X",
                    signal=days[i - 1],
                    entry=days[121],
                    side="BUY" if buy else "SELL",
                    layer=layer,
                    qty=q,
                    price=px,
                    fee=fee,
                    atr=5.0,
                    stop=stop,
                    requested=q,
                    capital=1e7,
                )
            )
        mv = held * float(bars[i, 3])
        daily.append(
            dict(
                day=d,
                cash=cash,
                mv=mv,
                nav=mv + cash,
                receivable=0.0,
                names=int(held > 0),
                largest=mv / (cash + mv),
                effective=float(held > 0),
                offered=int(i == 121),
                rejected=0,
                add_orders=int(i == 122 and not single),
                add_reject=0,
            )
        )
    return v, "C", plan, [{"X"} for d in days], daily, fills


@pytest.mark.parametrize("unified", [False, True])
def test_asymmetric_stops(unified):
    report = audit(*_ledger(unified=unified))
    assert report["max_sized_risk"] == pytest.approx(0.0075)
    assert report["max_actual_risk"] == pytest.approx(0.0075)
    assert report["actual_over"] == 0
    assert report["buys"] == report["sells"] == 2
    assert report["partials"] == int(not unified)


def test_fixed_sizing_records_true_risk():
    report = audit(*_ledger(fixed=True))
    assert report["actual_over"] == 1
    assert report["max_sized_risk"] == pytest.approx(0.0075)
    assert report["max_actual_risk"] == pytest.approx(0.01125)


def test_single_entry():
    report = audit(*_ledger(single=True))
    assert report["buys"] == report["sells"] == 1
    assert report["partials"] == 0


def test_anchor_and_signal_limit():
    plan = _plan()
    args = 12e6, 10e6, 10e6, 106.053, 5.0
    assert _ticket(*args, 1, plan)[0] == 4700
    plan["anchor"] = False
    assert _ticket(*args, 1, plan)[0] == 5600
    assert _ticket(*args, 0, plan)[0] == 5000
    assert _ticket(8e6, 10e6, 10e6, 106.053, 5.0, 0, plan)[0] == 4000


def test_cash_floor_and_zero_stop():
    q, target, _, _, stop = _ticket(1e7, 1e7, 2000.0, 10.0, 5.0, 0, _plan())
    assert q == 100 and target == 5000 and stop == 0.0


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "extra",
        "qty",
        "close",
        "buy_stop",
        "sell_stop",
        "initial_risk",
        "add_risk",
        "cap",
        "distance",
        "ready",
        "pool",
        "rejection",
        "nav",
        "sizing",
    ],
)
def test_tampered_ticket_or_daily_data(fault):
    v, k, p, pool, daily, fills = _ledger()
    if fault == "missing":
        del fills[1:]
    elif fault == "extra":
        fills.append(fills[-1])
    elif fault == "qty":
        fills[1]["qty"] += 100
    elif fault == "close":
        v.px["X"][122, 3] = 102.0
    elif fault == "buy_stop":
        fills[1]["stop"] -= 5.0
    elif fault == "sell_stop":
        fills[2]["stop"] += 5.0
    elif fault == "initial_risk":
        p["risks"][0] = 0.0035
    elif fault == "add_risk":
        p["risks"][1] = 0.001
    elif fault == "cap":
        p["caps"][1] = 0.02
    elif fault == "distance":
        p["stops"][0] = 2.0
    elif fault == "ready":
        v.ready["X"][120] = False
    elif fault == "pool":
        pool[122].clear()
    elif fault == "rejection":
        daily[2]["add_reject"] = 1
    elif fault == "nav":
        daily[-1]["nav"] += 0.01
    else:
        p["sizing"] = [2.0, 2.0]
    with pytest.raises(AssertionError):
        audit(v, k, p, pool, daily, fills)
