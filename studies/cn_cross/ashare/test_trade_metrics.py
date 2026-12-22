"""Synthetic checks for completed trades, tail contributions and excursions."""

from types import SimpleNamespace

import numpy as np
import pytest

from .trade_metrics import summarize


def _ticket(symbol, day, side, price, qty, fee=1):
    return dict(
        symbol=symbol,
        day=day,
        side=side,
        price=price,
        qty=qty,
        atr=1,
        commission=fee,
        slippage=0,
        transfer=0,
        stamp=0,
    )


def _book():
    # x receives 100 in cash and sells 40 then 60 shares. The low and high
    # on the last day are unavailable because the full exit is at the open.
    v = SimpleNamespace(
        days=["a", "b", "c"],
        ix={"a": 0, "b": 1, "c": 2},
        px={
            "x": np.array(
                [[10, 11, 9, 10, 500], [9, 10.8, 8.1, 9, 600], [9.9, 100, 1, 8, 600]]
            ),
            "y": np.array([[0] * 5, [0] * 5, [10, 101, 1, 100, 400]]),
        },
        events={"x": {1: dict(multiplier="0.9", cash="1", bonus="0", transfer="0")}},
    )
    return SimpleNamespace(
        v=v,
        p=dict(initial=10000),
        daily=[dict(day="c", nav=10140, holdings={"y": 1})],
        conversions=[],
        orders=[
            _ticket("x", "a", "BUY", 10, 100),
            _ticket("x", "b", "SELL", 9, 40),
            _ticket("x", "c", "SELL", 9.9, 60),
            _ticket("y", "c", "BUY", 10, 1),
        ],
        done=[
            dict(
                symbol="x",
                entry="a",
                exit="c",
                layers=1,
                capital=10000,
                nominal=0.02,
                net=51,
            ),
            dict(
                symbol="y",
                entry="c",
                exit="",
                layers=1,
                capital=10000,
                nominal=0.0002,
                net=89,
            ),
        ],
    )


def test_partial_and_unrealized():
    details = []
    stats = summarize(_book(), details)
    assert stats["closed_trades"] == stats["open_trades"] == 1
    assert stats["win_rate"] == 1 and np.isnan(stats["pf"])
    assert stats["avg_hold"] == 2 and stats["expectancy"] == 51
    assert stats["open_net"] == 89 and stats["mean_r"] == 51 / 200
    assert stats["mean_mfe"] == pytest.approx(0.20)
    assert stats["mean_mae"] == pytest.approx(-0.10)
    assert details[0]["sales"] == 2 and details[1]["hold"] == 0
    assert [t["name_rank"] for t in details] == [1, 0]


def test_conversion_and_reconciliation():
    b = _book()
    del b.orders[2]
    b.v.px["x"][2] = 0
    b.conversions = [dict(symbol="x", entry="a", settlement="c", qty=60, price=13.5)]
    b.done[0]["net"] = 268
    b.daily[0]["nav"] = 10357
    stats = summarize(b)
    assert stats["closed_net"] == 268 and stats["mean_mfe"] == pytest.approx(0.50)
    b.daily[0]["nav"] += 1
    with pytest.raises(AssertionError):
        summarize(b)
    b.done[0]["net"] += 1
    with pytest.raises(AssertionError):
        summarize(b)


def test_exit_order_streak_and_head_subtraction():
    b = _book()
    b.daily = [dict(day="c", nav=10009, holdings={})]
    b.v.events = {}
    b.v.px = {}
    b.orders = []
    b.done = []
    for name, net in reversed(list(zip("abcdef", [7, -3, -2, 4, 2, 1], strict=True))):
        b.v.px[name] = np.array(
            [[10, 10, 10, 10, 100], [10 + net] * 4 + [200], [0] * 5]
        )
        b.orders.extend(
            [
                _ticket(name, "a", "BUY", 10, 1, 0),
                _ticket(name, "b", "SELL", 10 + net, 1, 0),
            ]
        )
        b.done.append(
            dict(
                symbol=name,
                entry="a",
                exit="b",
                layers=1,
                capital=10000,
                nominal=0.0002,
                net=net,
            )
        )
    stats = summarize(b)
    assert stats["max_loss_streak"] == 2
    assert stats["pf"] == 14 / 5 and stats["payoff"] == 3.5 / 2.5
    assert stats["top3_share"] == 13 / 14 and stats["net_ex_top3"] == -4
    assert stats["pf_ex_top3"] == 1 / 5 and stats["mean_r_ex_top3"] == -2 / 3
