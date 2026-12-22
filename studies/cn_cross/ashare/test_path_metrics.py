"""Synthetic controls for timing, empirical loss tails and split exit effects."""

from types import SimpleNamespace

import numpy as np
import pytest

from .path_metrics import exit_summary, summarize


def _dates(n):
    return [f"2025-01-{i + 1:02}" for i in range(n)]


def test_peak_plateau_and_unresolved_later_drawdown():
    days = _dates(8)
    stats = summarize([100, 110, 110, 88, 99, 110, 109, 108, 107], days)
    assert stats["peak_day"] == days[1]
    assert stats["trough_day"] == days[2]
    assert stats["recovered_day"] == days[4]
    assert stats["trough_to_back"] == 2
    assert stats["peak_to_back"] == 3
    assert stats["underwater_max"] == 3
    assert stats["underwater_share"] == pytest.approx(5 / 8)
    assert stats["mdd"] == pytest.approx(0.20)
    squares = 0.20**2 + 0.10**2 + (1 + 4 + 9) / 110**2
    assert stats["ulcer"] == pytest.approx(np.sqrt(squares / 8))
    assert stats["roll_n"] == 0 and stats["calmar36"] is None


def test_open_drawdown_from_initial_balance_and_no_drawdown():
    stats = summarize([10, 9, 8, 9], _dates(3))
    assert stats["peak_day"] == "initial"
    assert stats["recovered_day"] == ""
    assert stats["underwater_max"] == 3
    assert stats["trough_to_back"] is None and stats["peak_to_back"] is None
    flat = summarize([10, 10, 10, 10], _dates(3))
    assert flat["ulcer"] == flat["underwater_max"] == flat["mdd"] == 0
    assert flat["mar"] is None and flat["trough_day"] == ""


def test_discrete_tail_uses_exact_number_of_days():
    nav = [100, 90] + [81] * 19 + [40.5]
    stats = summarize(nav, _dates(21))
    assert stats["tail_n"] == 2
    assert stats["worst_loss"] == pytest.approx(0.50)
    assert stats["var95"] == pytest.approx(0.10)
    assert stats["cvar95"] == pytest.approx(0.30)
    assert summarize(nav[:-1], _dates(20))["tail_n"] == 1


def test_window_includes_prior_close_and_excludes_partial_month():
    # Single monthly observations suffice to check the exact bounds.
    days = [f"{2022 + i // 12}-{i % 12 + 1:02}-06" for i in range(38)]
    returns = np.array([0.2, -0.1] + [0.002] * 35 + [-0.6])
    nav = np.r_[1.0, np.cumprod(1 + returns)]
    stats = summarize(nav, days)
    assert stats["roll_n"] == 2
    # The pre-existing drawdown has not recovered when the final 60% loss hits.
    assert stats["mdd"] == pytest.approx(1 - 0.9 * 1.002**35 * 0.4)
    assert stats["peak_day"] == days[0] and stats["trough_day"] == days[-1]
    assert stats["mdd36"] == pytest.approx(0.10)
    assert stats["annual36"] == pytest.approx((nav[-2] / nav[1]) ** 7 - 1)
    assert stats["calmar36"] == pytest.approx(stats["annual36"] / 0.1)
    assert stats["roll_worst_dd"] == pytest.approx(0.10)
    assert stats["roll_positive"] == 0.5
    ratios = [
        np.sqrt(252) * r.mean() / r.std(ddof=1) for r in (returns[:36], returns[1:37])
    ]
    assert stats["roll_p10"] == pytest.approx(np.quantile(ratios, 0.10))
    assert stats["roll_min"] == pytest.approx(min(ratios))
    assert stats["roll_median"] == pytest.approx(np.mean(ratios))


@pytest.mark.parametrize(
    "nav,days",
    [
        ([1, 1], _dates(2)),
        ([1, 0], _dates(1)),
        ([1, np.nan], _dates(1)),
        ([1, 2, 3], _dates(2)[::-1]),
        ([1, 2, 3], ["2026-01-02", "2026-03-02"]),
    ],
)
def test_reject_corrupt_input(nav, days):
    with pytest.raises(ValueError):
        summarize(nav, days)


def test_partial_stop_counted_once_at_final_fill():
    days = _dates(4)
    bars = [(10, 10, 10, 10, 1), (10, 10, 9, 9, 1)] + [(8, 8, 8, 8, 1)] * 2
    b = SimpleNamespace(
        v=SimpleNamespace(days=days, px={"s": bars}, events={}),
        p={"trail": 0.12},
        sells={},
        pending={},
        daily=[
            dict(day=d, holdings={"s": q} if q else {}, pending_exits=n, nav=2500)
            for d, (q, n) in zip(
                days, [(200, 0), (200, 1), (150, 1), (0, 0)], strict=True
            )
        ],
        orders=[dict(day=days[0], side="BUY", symbol="s", qty=200, price=10, atr=0.5)],
    )
    for day, qty, price, status in (
        (days[2], 50, 8, "partial"),
        (days[3], 150, 9, "filled"),
    ):
        b.orders.append(
            dict(
                day=day,
                symbol="s",
                side="SELL",
                signal=days[1],
                reason="stop",
                qty=qty,
                price=price,
                status=status,
                submitted=200 if qty == 50 else 150,
                commission=1,
                transfer=0,
                slippage=0,
                stamp=0,
            )
        )
    stats = exit_summary(b)
    assert stats["exit_signals"] == stats["exit_filled"] == stats["exit_delayed"] == 1
    assert stats["exit_gap_mean"] == pytest.approx(-52 / 1800)
    assert stats["exit_nav_min"] == pytest.approx(-52 / 2500)
    b.orders.pop()
    b.daily.pop()
    b.sells["s"] = (days[1], [0], "stop")
    stats = exit_summary(b)
    assert stats["exit_pending"] == 1 and stats["exit_filled"] == 0
    assert stats["exit_gap_mean"] is None
