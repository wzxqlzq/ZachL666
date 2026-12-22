"""Synthetic checks of the post-trim diagnostic, including censored horizons."""

from types import SimpleNamespace

import numpy as np
import pytest

from studies.cn_cross.validation.dynamic_exit import analyze


def _inputs():
    days = [str(i) for i in range(25)]
    bars = np.full((len(days), 5), 100.0)
    bars[:, 4] = 1
    return SimpleNamespace(
        days=days,
        ix={d: i for i, d in enumerate(days)},
        px={"A": bars, "B": bars.copy()},
        events={},
    )


def _sale(symbol, day, qty, reason="cap"):
    return dict(
        entry="0",
        symbol=symbol,
        side="SELL",
        day=str(day),
        signal=str(day - 1),
        price=99.95,
        qty=qty,
        reason=reason,
    )


def _book(*fills):
    return SimpleNamespace(fills=fills, p={"slip": 0.0005})


def test_rebase_only_actions_after_sale_including_horizon():
    v = _inputs()
    v.events["A"] = {
        i: {"multiplier": f}
        for i, f in [(1, "0.7"), (8, "0.5"), (21, "0.8"), (22, "0.2")]
    }
    v.px["A"][21, 3] = 44.0
    v.px["B"][22, 3] = 80.0
    out = analyze(
        _book(
            _sale("A", 1, 100),
            _sale("A", 1, 50, "budget"),
            _sale("B", 2, 100, "budget"),
            _sale("A", 3, 100, "trail"),
        ),
        v,
    )
    assert out["trim_events"] == out["trim_n20"] == 2
    assert out["trim_up20"] == out["trim_down20"] == 0.5
    assert out["trim_cap_amount"] == pytest.approx(100 * 99.95)
    assert out["trim_budget_amount"] == pytest.approx(150 * 99.95)
    assert out["trim_wret20"] == pytest.approx(-0.02)
    assert out["trim_avoid20"] == pytest.approx(5 * 99.95)


def test_fixed_horizon_does_not_skip_suspensions_or_fill_tail():
    v = _inputs()
    v.px["A"][21, 4] = 0
    out = analyze(_book(_sale("A", 1, 100), _sale("B", 4, 100), _sale("A", 5, 100)), v)
    assert out["trim_tail"] == out["trim_missing"] == out["trim_n20"] == 1
    assert out["trim_amount"] == 3 * out["trim_amount20"]
    assert out["trim_up20"] == out["trim_down20"] == out["trim_wret20"] == 0
    assert not any(analyze(_book(), v).values())


def test_slippage_signal_and_add_lock_per_campaign():
    v = _inputs()
    x = _sale("A", 2, 100)
    add = dict(side="BUY", symbol="A", entry="0", day="4", layer=2)
    for bad in [dict(x, signal="2"), dict(x, price=100), dict(x, entry="2")]:
        with pytest.raises(AssertionError):
            analyze(_book(bad), v)
    with pytest.raises(AssertionError):
        analyze(_book(x, add), v)
    # The same symbol may be bought and then scaled in on a later campaign.
    analyze(_book(x, dict(add, entry="3")), v)
