from types import SimpleNamespace

import pytest

from studies.cn_cross.ashare.exit_check import FULL, TRIM, reconstruct, stats


def sell(day, reason, qty, price, status="filled"):
    return dict(
        day=day,
        symbol="S",
        side="SELL",
        signal="B",
        reason=reason,
        qty=qty,
        submitted=200,
        price=price,
        status=status,
        commission=float(bool(qty)),
        stamp=0,
        transfer=0,
        slippage=0,
    )


def book(bars, positions, tickets, width=0.12):
    days = "ABCD"[: len(bars)]
    return SimpleNamespace(
        v=SimpleNamespace(days=days, px={"S": bars}, events={}),
        orders=[
            dict(day="A", symbol="S", side="BUY", qty=100, price=10, atr=0.5),
            *tickets,
        ],
        p={"trail": width},
        daily=[
            dict(day=d, holdings={"S": qty} if qty else {}, pending_exits=n, nav=2000)
            for d, (qty, n) in zip(days, positions, strict=True)
        ],
        sells={},
        pending={},
    )


def test_stop_priority_locked_ex_day_retries_with_original_basis():
    b = book(
        [(10, 11, 10, 10, 1), (10, 10, 8, 8.8, 1), (4, 5, 4, 5, 1), (4.3, 5, 4, 5, 1)],
        [(100, 0), (100, 1), (200, 1), (0, 0)],
        [sell("C", "stop", 0, 0, "locked"), sell("D", "stop", 200, 4.3)],
    )
    b.v.events["S"] = {
        2: dict(multiplier=4.3 / 8.8, bonus="1", transfer="0", cash=".2")
    }
    events, end = reconstruct(b)
    r = stats(events, end, FULL)
    assert r["signals"] == r["fills"] == r["locked"] == r["delayed_fills"] == 1
    assert events[0]["net_gap"] is None and events[1]["signal_mark"] == 8.8
    assert r["gross_mean"] == pytest.approx(0)
    assert r["net_mean"] == pytest.approx(-1 / 880)
    assert r["worst_gap_nav"] == pytest.approx(-1 / 2000)
    del b.orders[1]
    with pytest.raises(AssertionError, match="missing exit"):
        reconstruct(b)


def test_width_changes_trigger_and_unattempted_last_day_count():
    b = book([(10, 11, 10, 10, 1), (10, 12, 10, 10.5, 1)], [(100, 0), (100, 1)], [])
    b.sells = {"S": ("B", [0], "trail")}
    r = stats(*reconstruct(b), FULL)
    assert r["signals"] == r["pending"] == 1 and r["attempts"] == 0
    assert r["worst_gap"] is None
    b.p["trail"] = 0.13
    b.daily[1]["pending_exits"] = 0
    b.sells = {}
    assert stats(*reconstruct(b), FULL)["signals"] == 0


def test_dynamic_reduction_does_not_enter_stop_statistics():
    b = book(
        [(10, 10, 10, 10, 1), (10, 11, 10, 10, 1), (10, 10, 10, 10, 1)],
        [(100, 0), (100, 0), (0, 0)],
        [sell("C", "reduce_cap", 100, 10)],
    )
    events, end = reconstruct(b)
    assert stats(events, end, FULL)["signals"] == 0
    assert stats(events, end, TRIM)["net_mean"] == pytest.approx(-0.001)
