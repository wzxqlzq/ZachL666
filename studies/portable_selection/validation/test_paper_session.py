from types import SimpleNamespace
import pytest
from studies.portable_selection.experiments.paper_append import append
from studies.portable_selection.experiments.paper_session import compare_previous
from studies.portable_selection.experiments.paper_feed import cent
from studies.portable_selection.experiments.paper_book import stats


def fixtures():
    names = {str(j): "stock" for j in range(300)}
    rows = [
        dict(
            day="2026-12-21",
            symbol=s,
            member=1,
            st=0,
            preclose=10,
            lower=9,
            upper=11,
            cash=0,
            volume=200,
            open=10,
            high=10,
            low=10,
            close=10,
        )
        for s in names
    ]
    prior = dict(
        days=["2026-12-18"],
        names=names,
        events=[],
        rows=[dict(day="2026-12-18", symbol=s, close=10) for s in names],
    )
    p = SimpleNamespace(rules=SimpleNamespace(limit_prices=lambda *args: (9, 11)))
    return p, prior, rows


def test_increment_new_object():
    p, old, rows = fixtures()
    rows[0].update(volume=0, open=0, high=0, low=0, close=0)
    new = append(p, old, "2026-12-21", rows, "20261218", "unit")
    assert len(new["rows"]) == 600 and len(old["rows"]) == 300
    assert old["days"] == ["2026-12-18"]
    assert cent(10.145) == 10.15


@pytest.mark.parametrize(
    "bad",
    [
        dict(upper=12),
        dict(close=11),
        dict(preclose=9),
        dict(st=2),
        dict(member=0),
        dict(open=10.001),
        dict(day="2026-12-18"),
        dict(symbol="1"),
        dict(volume=0),
    ],
)
def test_increment_stops(bad):
    p, old, rows = fixtures()
    rows[0].update(bad)
    with pytest.raises(ValueError):
        append(p, old, "2026-12-21", rows, "20261218", "unit")


def test_freeze_catches_prior_revisions():
    old = dict(daily=[10], orders=[])
    new = dict(daily=[10, 11], orders=[])
    prev = dict(asof="2026-12-18", auction=old, guard02=old)
    today = dict(asof="2026-12-21", auction=new, guard02=new)
    compare_previous(prev, today)
    new["daily"][0] = 11
    with pytest.raises(ValueError):
        compare_previous(prev, today)


def test_mark_is_not_closed_trade():
    b = SimpleNamespace(
        p={"initial": 100},
        daily=[dict(day="2026-12-21", nav=95)],
        done=[{"exit": ""}, {"exit": "2026-12-21"}],
        orders=[],
        halt="",
        trades={"s": 1},
    )
    marks = stats(b, "2026-12-21")
    assert marks["held"] == marks["closed"] == 1 and marks["mdd"] == pytest.approx(0.05)
