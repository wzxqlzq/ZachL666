"""A suspended conversion has a carrying mark until settlement. No synthetic order."""

from types import SimpleNamespace
import pytest
from .terminal_ledger import audit
from .test_ledger import _sample, STOCK, DATES
from .neighbours import PairedBook
from .paired_compare import rank


def test_dividend_and_conversion():
    v, daily, tape = _sample()
    v.px[STOCK][122:] = 0
    daily[2] = dict(daily[1], day=DATES[2])
    daily[3] = dict(
        day=DATES[3],
        holdings={},
        cash=7993.98 + 20.01 + 250 * 8.8,
        receivable=0,
        mv=0,
        nav=7993.98 + 20.01 + 250 * 8.8,
    )
    schedule = {
        DATES[2]: {STOCK: dict(settlement=DATES[3], ratio=2, successor_open=4.4)}
    }
    assert audit(v, daily, tape[:2], schedule, initial=10000)["fills"] == 1
    with pytest.raises(AssertionError):
        audit(v, daily, tape, schedule, initial=10000)
    daily[2]["cash"] += 1
    with pytest.raises(AssertionError):
        audit(v, daily, tape[:2], schedule, initial=10000)


def test_frozen_conversion_after_sizing():
    holding = SimpleNamespace(shares=50)
    account = SimpleNamespace(positions={STOCK: holding}, marks={STOCK: 10}, cash=10)
    t = dict(
        end_exclusive=DATES[0],
        settlement=DATES[2],
        terminal_type="conversion_open_proxy",
        recovery=13,
    )
    recorded = []
    b = SimpleNamespace(
        frozen={STOCK: t},
        account=account,
        conversions=[],
        trades={STOCK: SimpleNamespace(entry="prior")},
        close_trade=lambda s, d: recorded.append((s, d, account.marks[s])),
    )
    PairedBook.cash_claims(b, DATES[1])
    assert account.cash == 10 and account.marks[STOCK] == 10
    PairedBook.cash_claims(b, DATES[2])
    assert recorded == [(STOCK, DATES[2], 13)] and account.cash == 660 and not b.trades
    assert b.conversions[0]["change"] == 150


def test_drawdown_limit_before_sharpe():
    assert [
        x["rank"]
        for x in rank([dict(sharpe=1, drawdown=-0.30), dict(sharpe=2, drawdown=-0.301)])
    ] == [0, 1]
