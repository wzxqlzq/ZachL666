from types import SimpleNamespace

import pytest

from studies.cn_cross.validation.adaptive_selection import diagnose, order


def test_signed_trend_order_and_ties_use_only_the_previous_close():
    scores = {"C": 0.5, "A": -0.8, "B": 0.5, "D": 0.0}

    def prior(s, i):
        assert i == 20
        return 0.01, scores[s]

    assert order(scores, prior, 21, "trend") == list("BCDA")
    assert order(scores, None, 21, "code") == list("ABCD")
    assert order(scores, None, 21, "reverse") == list("DCBA")
    assert order([], prior, 21, "trend") == []
    with pytest.raises(ValueError):
        order(scores, prior, 21, "unknown")
    with pytest.raises(ValueError):
        order(scores, prior, 0, "trend")


def _entry(s, day, price):
    return dict(
        symbol=s,
        entry=day,
        day=day,
        layer=1,
        side="BUY",
        qty=100,
        price=price,
        signal="Thu",
    )


def _sell(s, day, reason):
    return dict(symbol=s, entry="Fri", day=day, side="SELL", reason=reason)


def test_next_session_dedup_competition_and_tail():
    v = SimpleNamespace(ix={"Thu": 120, "Fri": 121, "Mon": 122, "Tue": 123})
    b = SimpleNamespace(
        p={"initial": 10000},
        daily=[
            dict(day="Fri", offered=3, rejected=1, nav=10000),
            dict(day="Mon", offered=2, rejected=2, nav=20000),
            dict(day="Tue", offered=1, rejected=0, nav=20000),
        ],
        lines=[{"A": 0.25, "B": 0.30}, {"A": 0.25}, {"A": 0.25, "B": 0.20}],
        marked=[{"A": 2600, "B": 3000}, {"A": 1500}, {"A": 1400, "B": 4000}],
        fills=[
            _entry("A", "Fri", 10),
            _entry("B", "Fri", 20),
            _sell("B", "Mon", "trail"),
            _sell("A", "Mon", "cap"),
            _sell("A", "Mon", "cap"),
            _sell("A", "Mon", "budget"),
            _sell("A", "Tue", "budget"),
            _entry("B", "Tue", 20),
        ],
    )
    scores = {("A", 120): (0.02, 0.2), ("B", 120): (0.03, 0.7), ("B", 122): (0.04, 0)}
    r = diagnose(b, v, lambda s, i: scores[s, i])
    assert r["first_count"] == 3
    assert r["multi_days"] == r["ration_days"] == r["entry_over"] == 1
    assert r["contest_days"] == r["next_n"] == 2
    assert r["next_cap"] == r["next_budget"] == r["next_both"] == r["next_any"] == 1
    assert r["next_rate"] == 0.5
    assert r["entry_eff"] == pytest.approx(0.3)
    assert r["entry_eff_weighted"] == pytest.approx(0.4)
    assert r["entry_atr_pct"] == pytest.approx(0.03)
    assert r["entry_line"] == pytest.approx(0.25)


def test_no_entries():
    b = SimpleNamespace(p={"initial": 1.0}, daily=[], lines=[], marked=[], fills=[])
    assert not any(diagnose(b, None, None).values())


def test_two_days_after_first_fill_is_not_a_conflict_even_if_addition_yesterday():
    v = SimpleNamespace(ix={"Thu": 120, "Fri": 121, "Mon": 122, "Tue": 123})
    b = SimpleNamespace(
        p={"initial": 10000},
        daily=[
            dict(day=day, offered=int(day == "Fri"), rejected=0, nav=10000)
            for day in ("Fri", "Mon", "Tue")
        ],
        lines=[{"A": 0.25}] * 3,
        marked=[{"A": 1000}, {"A": 2600}, {"A": 2200}],
        fills=[
            _entry("A", "Fri", 10),
            dict(_entry("A", "Mon", 15), entry="Fri", signal="Fri", layer=2),
            _sell("A", "Tue", "cap"),
        ],
    )
    row = diagnose(b, v, lambda s, i: (0.02, 0.1))
    assert row["next_n"] == row["first_count"] == 1
    assert row["next_any"] == row["entry_over"] == 0
