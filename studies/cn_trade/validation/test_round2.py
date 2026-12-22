from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
import pytest

from vnpy_research.config import TurtleSettings
from vnpy_research.strategies import Context
from studies.cn_trade.strategies.round2 import LABELS, ExitRule
from studies.cn_trade.validation.replay_round2 import giveback


def context(i=0, high=100, close=100, entry=100, stop=60, spread=1):
    day = datetime(2020, 1, 1, 15) + timedelta(days=i)

    def bar(d, hi, lo, px):
        return SimpleNamespace(
            datetime=d,
            vt_symbol="000001.SZSE",
            open_price=entry,
            high_price=hi,
            low_price=lo,
            close_price=px,
        )

    bars = [
        bar(day - timedelta(days=n), 90 + spread, 90 - spread, 90)
        for n in range(55, 0, -1)
    ]
    return Context(
        bar(day, high, min(close, entry), close), day, bars, 10_000_000, 100, 1000, stop
    )


def model(key, events=None):
    return ExitRule(TurtleSettings(), key, events or {}, 5)


@pytest.mark.parametrize("key", LABELS)
def test_preserve_entry_budget_and_stop(key):
    m = model(key)
    s = m.on_bar(replace(context(), shares=0))
    assert s.reason == "breakout" and s.channel == 91 and s.risk == 100000
    assert s.stop_distance == 4 and s.requested == 25000
    assert m.on_bar(context(1, close=60)).reason == "fixed_stop"


def test_ratcheting_and_reset():
    m = model("S3")
    assert m.on_bar(context()) is None
    assert m.on_bar(context(1, close=94, spread=3)).channel == 94
    assert m.on_bar(context(3, high=50, close=49, entry=48, stop=40)) is None


def test_rebase_high_through_missing_session():
    a = SimpleNamespace(ex=context(1).closed_at.date(), multiplier=0.5)
    m = model("S5", {"000001.SZSE": [a]})
    assert m.on_bar(context()) is None
    assert m.on_bar(context(3, high=48, close=46, entry=46, stop=30)) is None
    assert m.on_bar(context(4, high=46, close=45, entry=46, stop=30)).channel == 45


def test_tier_and_time():
    m = model("S7")
    assert m.on_bar(context(high=118, close=110)) is None
    assert m.on_bar(context(1, high=125, close=121)) is None
    assert m.on_bar(context(2, high=160, close=147)).channel == pytest.approx(148.8)
    m = model("S8")
    for i in range(19):
        assert m.on_bar(context(i)) is None
    assert m.on_bar(context(19)).reason == "time_stop"


def test_giveback_excludes_principal_and_late_gap_up():
    assert giveback(10, -4) == (10, 10)
    assert giveback(0, -4) == (0, 0)
    assert giveback(10, 12) == (12, 0)
    assert giveback(10, 6) == (10, 4)
