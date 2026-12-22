from types import SimpleNamespace
from studies.cn_rollsix.strategies.grid_history import earlier, HistoricalEngine


def test_transfer():
    for date, amount in (
        ("2012-05-31", 10),
        ("2012-06-01", 7.5),
        ("2012-09-03", 6),
        ("2015-08-03", 0.6),
    ):
        assert earlier(date, "BUY", 10000, 3) == dict(
            commission=5.0, transfer=amount, stamp=0.0, total=5 + amount
        )
        assert earlier(date, "SELL", 10000, 3)["total"] == 35 + amount
    assert earlier("2011-01-10", "SELL", 100, 3)["transfer"] == 1


def test_ex_date_first_and_payout_later():
    day = "2011-06-17"
    b = SimpleNamespace(
        day=day,
        dividend=540.0,
        escrow=20.0,
        locked=0.0,
        due=None,
        actions={day: {"pay": "2011-07-15"}},
        released=0,
    )

    def handle():
        b.escrow += b.dividend

    HistoricalEngine.distribute(b, handle)
    assert b.escrow == 560 and b.arrival == 0 and b.locked == 540
    b.day = "2011-07-15"
    b.dividend = 0
    HistoricalEngine.distribute(b, handle)
    assert b.escrow == 560 and b.arrival == 540 and b.released == 540 and b.locked == 0
