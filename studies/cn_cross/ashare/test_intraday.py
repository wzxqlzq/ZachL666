"""Synthetic bar fixtures only. They do not represent historical trading."""

from hashlib import sha256

import pytest

from studies.cn_cross.ashare.intraday import from_rows, load_session, match

BASE = dict(symbol="600000.SSE", day="2024-03-01", minutes=5, lower=9, upper=11)
PIN = sha256(b"synthetic session").hexdigest()
BUY = dict(side="BUY", qty=1000, delay=5, participation=0.01)


def session(*bars, **options):
    config = BASE | options
    rows = []
    for i, (price, volume) in enumerate(bars):
        h, m = divmod(570 + config["minutes"] * i, 60)
        rows.append(dict(start=f"{h:02}:{m:02}", open=price, volume=volume))
    return from_rows(rows, sha256=PIN, **config)


def test_csv_and_pin(tmp_path):
    path = tmp_path / "synthetic.csv"
    data = (
        b"symbol,day,start,minutes,open,volume\n"
        b"600000.SSE,2024-03-01,09:30,5,10.00,100000\n"
        b"600000.SSE,2024-03-01,09:35,5,10.01,20000\n"
    )
    path.write_bytes(data)
    pin = sha256(data).hexdigest()
    s = load_session(path, **BASE, sha256=pin, first_includes_auction=True)
    assert s.sha256 == pin and s.first_includes_auction
    assert match(s, **BUY).remaining == 800
    with pytest.raises(ValueError, match="SHA-256"):
        load_session(path, **BASE, sha256=PIN)
    assert path.read_bytes() == data


@pytest.mark.parametrize("minutes", [1, 5])
@pytest.mark.parametrize("delay", [5, 15, 30])
def test_closed_interval_sizes_next_open(minutes, delay):
    rows = [(10, 100000)] * (delay // minutes)
    s = session(*rows, (10.01, 20100), minutes=minutes)
    actual = match(s, **(BUY | dict(delay=delay)))
    assert actual.remaining == 800
    (fill,) = actual.fills
    assert fill.start == {5: "09:35", 15: "09:45", 30: "10:00"}[delay]
    assert fill.submitted == (1000,)
    assert fill.price == 10.01 and fill.filled == 200
    assert fill.status == "partial"


@pytest.mark.parametrize(
    "price, volume, status",
    [(11, 90000, "price_limit"), (None, 0, "no_volume"), (10, 9999, "no_capacity")],
)
def test_live_bar_cannot_change_order_size(price, volume, status):
    s = session((10, 35900), (price, volume), (9.99, 100000))
    result = match(s, **BUY)
    assert not result.fills and result.remaining == BUY["qty"]
    (attempt,) = result.attempts
    assert attempt.submitted == (300,) and attempt.price is None
    assert attempt.status == status


def test_sell_limit_partial_and_odd_remainder():
    s = session((10, 100000), (9, 100000), (10, 100000))
    sell = dict(side="SELL", qty=350, delay=5, held=350, participation=0.01)
    r = match(s, **sell, slices=2)
    assert r.attempts[0].status == "price_limit"
    assert r.attempts[1].submitted == (200,) and r.remaining == 150
    # One liquidation at 09:40 may close the full balance including odd shares.
    assert match(s, **(sell | {"delay": 10})).remaining == 0
    with pytest.raises(ValueError):
        match(s, **(sell | {"held": 300}))


def test_preallocated_slices_do_not_recycle_unfilled_shares():
    s = session((10, 100000), (11, 100000), (10, 25000), (10, 90000))
    r = match(s, **BUY, slices=3)
    assert [a.planned for a in r.attempts] == [300, 300, 400]
    assert [a.submitted for a in r.attempts] == [(300,), (300,), (200,)]
    assert [a.filled for a in r.attempts] == [0, 200, 200]
    assert r.remaining == 600


def test_limit_split_shares_compete_for_one_participation_budget():
    s = session((10, 20000000), (10, 10003000))
    r = match(s, side="BUY", qty=1200000, delay=5, participation=0.10)
    (a,) = r.attempts
    assert a.submitted == (1000000, 200000)
    assert a.child_fills == (1000000, 300)
    assert a.filled == 1000300 and r.remaining == 199700


def test_star_minimum_and_empty_previous_interval():
    s = session(
        (10, 100000), (10, 100000), (None, 0), (10, 100000), symbol="688001.SSE"
    )
    r = match(s, **(BUY | dict(qty=319)), slices=3)
    assert r.remaining == 0 and r.attempts[0].submitted == (319,)
    with pytest.raises(ValueError):
        match(s, **(BUY | dict(qty=199)))
    assert match(s, **(BUY | dict(delay=15))).attempts[0].submitted == ()


@pytest.mark.parametrize(
    "changes",
    [
        dict(delay=0),
        dict(delay=1),
        dict(delay=10),
        dict(ready_at=5),
        dict(slices=0),
        dict(slices=2),
        dict(participation=0),
        dict(participation=1.01),
        dict(participation=float("nan")),
        dict(qty=101),
    ],
)
def test_invalid_orders(changes):
    with pytest.raises(ValueError):
        match(session((10, 100000), (10, 100000)), **(BUY | changes))


@pytest.mark.parametrize(
    "changes",
    [
        dict(start="09:30"),
        dict(start="09:40"),
        dict(day="2024-03-04"),
        dict(symbol="000001.SZSE"),
        dict(minutes=1),
        dict(volume=-1),
        dict(volume=0),
        dict(open=None),
        dict(open=11.01),
        dict(open=10.005),
    ],
)
def test_reject_gaps_and_bad_rows(changes):
    first = dict(start="09:30", open=10.0, volume=100)
    second = first | dict(start="09:35") | changes
    with pytest.raises(ValueError):
        from_rows([first, second], sha256=PIN, **BASE)


def test_require_supported_market_and_morning():
    for opts in [
        dict(symbol="AAPL.NASDAQ"),
        dict(symbol="00005.SEHK"),
        dict(day="2024-03-02"),
        dict(minutes=15),
    ]:
        with pytest.raises(ValueError):
            session((10, 100000), **opts)
    with pytest.raises(ValueError):
        session(*([(10, 100000)] * 25))
