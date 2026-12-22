"""Boundary checks for the Shanghai and Shenzhen execution assumptions."""

import pytest

from studies.cn_cross.ashare.rules import (
    buy_lots,
    costs,
    limit_prices,
    max_qty,
    sell_lots,
    split_lots,
)

SH = "601868.SSE"
SZ = "000001.SZSE"
CY = "300750.SZSE"
STAR = "688001.SSE"
DAY = "2025-07-22"


@pytest.mark.parametrize(
    "symbol",
    [
        "AAPL.NASDAQ",
        "00700.SEHK",
        "000001.SSE",
        "510300.SSE",
        "600000.SZSE",
        "200001.SZSE",
        "900901.SSE",
        "430047.BSE",
    ],
)
def test_no_other_market_or_asset_class(symbol: str) -> None:
    with pytest.raises(ValueError):
        limit_prices(symbol, DAY, 10)
    with pytest.raises(ValueError):
        buy_lots(symbol, 200)
    with pytest.raises(ValueError):
        sell_lots(symbol, 50, 50)
    with pytest.raises(ValueError):
        split_lots(symbol, "BUY", 200)
    with pytest.raises(ValueError):
        costs(symbol, DAY, "SELL", 100, 10)


def test_limit_rounding_and_reference_prices() -> None:
    assert limit_prices(SH, DAY, 2.55) == (2.30, 2.81)
    assert limit_prices(SH, "2025-07-23", 2.81) == (2.53, 3.09)
    assert limit_prices(SZ, DAY, 10.05) == (9.05, 11.06)
    assert limit_prices(SH, DAY, 0.02) == (0.01, 0.03)
    assert limit_prices(SZ, DAY, 0.01) == (0.01, 0.02)
    with pytest.raises(ValueError):
        limit_prices(SH, DAY, 0)
    with pytest.raises(ValueError):
        limit_prices(SH, "2027-01-01", 10)


@pytest.mark.parametrize("symbol", [SH, SZ])
def test_main_board_st_transition(symbol: str) -> None:
    assert limit_prices(symbol, "2026-07-03", 10, True) == (9.5, 10.5)
    assert limit_prices(symbol, "2026-07-06", 10, True) == (9.0, 11.0)
    assert limit_prices(symbol, "2026-07-03", 10) == (9.0, 11.0)


def test_growth_boards() -> None:
    assert limit_prices(CY, "2020-08-21", 10) == (9, 11)
    assert limit_prices(CY, "2020-08-24", 10) == (8, 12)
    assert limit_prices(CY, DAY, 10, True) == (8, 12)
    assert limit_prices(STAR, DAY, 10, True) == (8, 12)
    assert max_qty(CY, "2020-08-21") == 1_000_000
    assert max_qty(CY, "2020-08-24") == 300_000


@pytest.mark.parametrize("symbol", [SH, SZ, CY])
def test_rounding_main_and_chinext(symbol: str) -> None:
    assert buy_lots(symbol, -1) == 0
    assert buy_lots(symbol, 0) == 0
    assert buy_lots(symbol, 199.9) == 100
    assert sell_lots(symbol, 300, 325) == 300
    assert sell_lots(symbol, 324, 325) == 300
    assert sell_lots(symbol, 325, 325) == 325
    assert sell_lots(symbol, 300, 25) == 25
    assert sell_lots(symbol, 24, 25) == 0
    assert sell_lots(symbol, 0, 0) == 0
    with pytest.raises(ValueError):
        split_lots(symbol, "BUY", 101)


def test_star_one_share_increments() -> None:
    assert buy_lots(STAR, 199.9) == 0
    assert buy_lots(STAR, 200) == 200
    assert buy_lots(STAR, 201.8) == 201
    assert sell_lots(STAR, 201, 305) == 201
    assert sell_lots(STAR, 199, 202) == 0
    assert sell_lots(STAR, 99, 99) == 99
    assert split_lots(STAR, "SELL", 99) == (99,)
    with pytest.raises(ValueError):
        split_lots(STAR, "BUY", 199)


def test_child_order_sizes_and_tails() -> None:
    assert split_lots(SH, "BUY", 0) == ()
    assert split_lots(SH, "BUY", 2_126_400) == (1_000_000, 1_000_000, 126_400)
    assert split_lots(SZ, "SELL", 1_000_037) == (1_000_000, 37)
    assert split_lots(CY, "BUY", 300_100, "2020-08-21") == (300_100,)
    assert split_lots(CY, "BUY", 300_100, "2020-08-24") == (300_000, 100)
    for side in ("BUY", "SELL"):
        for qty in (100_000, 100_001, 200_199, 200_200, 300_429):
            tickets = split_lots(STAR, side, qty)
            assert sum(tickets) == qty
            assert all(200 <= n <= 100_000 for n in tickets)


@pytest.mark.parametrize("symbol", [SH, SZ])
def test_fee_cutovers_and_direction(symbol: str) -> None:
    assert costs(symbol, "2022-04-28", "BUY", 10_000, 10) == dict(
        commission=50, stamp=0, transfer=2, total=52
    )
    assert costs(symbol, "2022-04-29", "BUY", 10_000, 10)["transfer"] == 1
    assert costs(symbol, "2023-08-25", "SELL", 10_000, 10) == dict(
        commission=50, stamp=100, transfer=1, total=151
    )
    assert costs(symbol, "2023-08-28", "SELL", 10_000, 10) == dict(
        commission=50, stamp=50, transfer=1, total=101
    )


def test_minimum_and_fee_rounding() -> None:
    assert costs(SH, DAY, "BUY", 0, 0)["total"] == 0
    assert costs(SH, DAY, "BUY", 100, 2.81)["total"] == 5
    assert costs(SH, DAY, "SELL", 100, 5)["total"] == 5.26
    assert costs(SH, DAY, "BUY", 100, 5, 0, 0)["total"] == 0.01
    with pytest.raises(ValueError):
        costs(SH, DAY, "BUY", 100, -10)
    with pytest.raises(ValueError):
        costs(SH, DAY, "SELL", -1, 10)
    with pytest.raises(ValueError):
        costs(SH, DAY, "OTHER", 100, 10)
