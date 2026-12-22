"""Check threshold equality, exit choice, sleeve capital, costs and legacy sizing."""

from types import SimpleNamespace

import numpy as np
import pytest

from studies.cn_cross.validation.pursuit_audit import _ticket, audit
from studies.cn_cross.validation.test_split_audit import _ledger, _plan


def _options(step=0.5):
    return dict(
        initial=10_000_000.0,
        legacy=False,
        fee=0.0005,
        slip=0.0005,
        step=step,
        trail=0.0,
    )


@pytest.mark.parametrize("step", [0.5, 1.0, 1.5, 2.0])
@pytest.mark.parametrize("hit", [False, True])
def test_step_boundary(step, hit):
    v, k, _, pool, days, tickets = _ledger(single=not hit)
    p = dict(_plan(), **_options(step))
    threshold = tickets[0]["price"] + step * 5
    close = threshold if hit else np.nextafter(threshold, -np.inf)
    v.px["X"][121, 1] = max(105.0, close)
    v.px["X"][121, 3] = close
    row = days[1]
    row["mv"] = tickets[0]["qty"] * close
    row["nav"] = row["mv"] + row["cash"]
    row["largest"] = row["mv"] / row["nav"]
    result = audit(v, k, p, pool, days, tickets)
    assert result["buys"] == result["sells"] == 1 + int(hit)
    assert result["partials"] == int(hit)


def _legacy(trail=0.08, initial=5e6):
    days = [f"warm_{i}" for i in range(120)] + [f"2022-01-0{i}" for i in range(3, 7)]
    bars = np.zeros((124, 5))
    bars[120:] = [
        [196, 202, 192, 200, 1],
        [100, 109, 99, 100, 1],
        [101, 103, 98, 99, 1],
        [99, 100, 97, 99, 1],
    ]
    v = SimpleNamespace(
        days=days,
        ix={d: i for i, d in enumerate(days)},
        px={"X": bars},
        events={"X": {121: {"multiplier": "0.5"}}},
        levels=lambda s, i: (180.0, 100.0, 5.0) if i == 120 else (110.0, 100.0, 2.5),
    )
    policy = dict(
        **_plan(),
        **_options(),
    )
    policy.update(
        initial=initial,
        legacy=True,
        risks=[0.01],
        caps=[0.05],
        stops=[2.0],
        trail=trail,
        fee=0.001,
        slip=0.001,
        layered=False,
    )
    # Pending split halves N on day 121. 5m and 10m/3 acquire 10,000 and
    # 6,600 shares respectively. Both exceed the ignored synthetic 5% cap.
    qty = 10000 if initial == 5e6 else 6600
    entry_price = 100 * 1.001
    # 8% triggers on day 121. A 10% trail never triggers. For Turtle, day 121
    # closes exactly on the preceding low and only day 122 closes below it.
    exit_day = {0.08: 122, 0.1: None, 0.0: 123}[trail]
    cash = initial
    daily = []
    orders = []
    shares = 0
    for i in range(120, len(days)):
        if i in (121, exit_day):
            buy = i == 121
            px = entry_price if buy else float(bars[i, 0]) * 0.999
            fee = qty * px * 0.001
            shares += qty if buy else -qty
            cash += (-qty if buy else qty) * px - fee
            orders.append(
                dict(
                    day=days[i],
                    symbol="X",
                    signal=days[i - 1],
                    entry=days[121],
                    layer=1,
                    side="BUY" if buy else "SELL",
                    qty=qty,
                    requested=qty,
                    price=px,
                    fee=fee,
                    atr=2.5,
                    stop=entry_price - 5,
                    capital=initial,
                )
            )
        mv = shares * float(bars[i, 3])
        daily.append(
            dict(
                day=days[i],
                cash=cash,
                mv=mv,
                nav=cash + mv,
                receivable=0.0,
                names=int(shares > 0),
                effective=float(shares > 0),
                largest=mv / (cash + mv),
                offered=int(i == 121),
                rejected=0,
                add_orders=0,
                add_reject=0,
            )
        )
    return v, "A" if trail else "D", policy, [{"X"} for _ in days], daily, orders


@pytest.mark.parametrize("trail", [0.0, 0.10, 0.08])
@pytest.mark.parametrize("initial", [5e6, 1e7 / 3])
def test_legacy_deferred_adjustment_and_generic_exit(trail, initial):
    result = audit(*_legacy(trail, initial))
    assert result["buys"] == 1 and result["sells"] == int(trail != 0.10)
    assert result["max_fund"] > 0.19
    assert result["max_risk"] <= 0.01


def test_legacy_original_equity_and_cash():
    p = _legacy()[2]
    # A fall in previous NAV must not reduce the signal's target.
    assert _ticket(3e6, 5e6, 5e6, 100.0, 2.5, 0, p)[:3] == (10000, 10000, 5e6)
    assert _ticket(3e6, 5e6, 10000.0, 100.0, 2.5, 0, p)[:2] == (0, 10000)
    assert _ticket(3e6, 5e6, 15010.0, 100.0, 2.5, 0, p)[:2] == (100, 10000)


@pytest.mark.parametrize(
    "fault", ["fee", "slip", "original", "requested", "initial", "trail"]
)
def test_legacy_detects_bad_assumptions(fault):
    v, k, p, pool, days, orders = _legacy()
    if fault in ("fee", "slip"):
        p[fault] = 0.0005
    elif fault == "original":
        v.events["X"].clear()
    elif fault == "requested":
        orders[0]["requested"] = 5000
    elif fault == "initial":
        p["initial"] = 1e7
    else:
        p["trail"] = 0.10
    with pytest.raises(AssertionError):
        audit(v, k, p, pool, days, orders)
