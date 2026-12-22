"""Independent selection and auction comparisons on synthetic calendars."""

import csv
from types import SimpleNamespace

import numpy as np
import pytest

from studies.cn_cross.ashare.selection_check import POOLS, _breakout, _misses, report


def test_breakout_uses_prior_55_traded_days_and_known_actions():
    bars = np.ones((60, 5))
    bars[[0, 55, 57], 1] = 100  # Too old, suspended, and current session.
    bars[55, 4] = 0
    bars[1, 1] = 20
    bars[57, 3] = 11
    v = SimpleNamespace(
        ix={"sig": 57, "buy": 59},
        px={"x": bars},
        events={"x": {57: {"multiplier": 0.5}, 58: {"multiplier": 0.1}}},
    )
    x = dict(symbol="x", signal="sig", day="buy")
    pool = [{"x"} for _ in bars]
    assert _breakout(v, pool, x) == (10, 11)
    bars[57, 3] = 10
    with pytest.raises(AssertionError):
        _breakout(v, pool, x)
    bars[57, 3] = 11
    pool[58].clear()
    with pytest.raises(AssertionError):
        _breakout(v, pool, x)


@pytest.mark.parametrize("lag,detected", [(20, True), (21, False)])
def test_miss_requires_new_signal_and_uses_trading_calendar(lag, detected):
    v = SimpleNamespace(days=list(range(23)), ix={d: d for d in range(23)})
    orders = {
        (1, "x"): dict(
            signal=0,
            status="above_bid",
            qty=0,
            submitted=100,
            open=10.3,
            limit=10.2,
            upper=11,
            ref=10,
        ),
        (lag + 1, "x"): dict(day=lag + 1, signal=lag, status="filled", qty=100),
    }
    tag = dict(mechanism="guard02")
    (row,) = _misses(tag, v, orders, {(1, "x"): {"net": -100}})
    assert row["peer_net"] == -100
    assert row["fill_lag"] == (lag if detected else None)
    if detected:
        orders[lag + 1, "x"]["signal"] = 0
        with pytest.raises(AssertionError):
            list(_misses(tag, v, orders, {}))


def test_report_pairs_by_day_and_symbol_and_keeps_terminal_marks(tmp_path):
    pool = [{"x", "y"}] * 57
    bars = np.ones((57, 5))
    bars[55, 3] = 10
    v = SimpleNamespace(
        days=list(range(57)),
        ix={d: d for d in range(57)},
        pools=dict.fromkeys(POOLS.values(), pool),
        px={"x": bars, "y": bars},
        events={},
    )

    def account(guard):
        tickets, trades = [], []
        for s, op, pnl in [("x", 10, 30), ("y", 10.3, -20)]:
            filled = not guard or s == "x"
            tickets.append(
                dict(
                    day=56,
                    symbol=s,
                    side="BUY",
                    signal=55,
                    ref=10,
                    limit=10.2 if guard else 11,
                    upper=11,
                    open=op,
                    submitted=100,
                    qty=100 if filled else 0,
                    status="filled" if filled else "above_bid",
                    price=op if filled else 0,
                    amount=op * 100 if filled else 0,
                )
            )
            if filled:
                trades.append(dict(entry=56, symbol=s, exit="", layers=1, net=pnl))
        return SimpleNamespace(
            v=v,
            pool=pool,
            p={"initial": 10000},
            orders=tickets,
            done=trades,
            daily=[{"nav": 10030 if guard else 10010}],
        )

    records = {
        ("k", m, p): account(m == "guard02")
        for p in POOLS
        for m in ("auction", "guard02")
    }
    report(tmp_path, records)

    def read(label):
        with (tmp_path / f"selection_{label}.csv").open(encoding="utf-8") as f:
            return list(csv.DictReader(f))

    pairs = read("pairs")
    assert len(pairs) == 3 and all(float(t["jaccard"]) == 0.5 for t in pairs)
    assert float(pairs[0]["auction_only_net"]) == -20
    assert float(read("accounts")[0]["net_ex_top"]) == -20
    assert all(t["observed_days"] == "0" for t in read("misses"))
    with pytest.raises(FileExistsError):
        report(tmp_path, records)
