"""Offline regression tests for multi-market experiment matrices."""

import csv
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from vnpy.trader.constant import Exchange
from vnpy.trader.object import BarData
from vnpy_research import batch, cli
from vnpy_research.config import (
    DualMASettings,
    Execution,
    MomentumSettings,
    PortfolioConfig,
    RankSettings,
    TrendSettings,
    TurtleSettings,
    parse_config,
)
from vnpy_research.data import History
from vnpy_research.engine import replay
from vnpy_research.markets import MARKETS, MarketRules
from vnpy_research.selectors import Selection, build_schedule
from vnpy_research.strategies import Context, DualMA

START = date(2026, 6, 18)
END = date(2026, 6, 23)
A = "AAPL.NASDAQ"
B = "MSFT.NASDAQ"


def raw_matrix() -> dict:
    path = Path(__file__).parents[1] / "examples" / "strategy_matrix.json"
    return {**json.loads(path.read_text("utf-8")), "start": str(START), "end": str(END)}


def sample(rules: MarketRules, symbols: list[str]) -> History:
    sessions = rules.sessions(START, END)
    history = History(sessions=sessions)
    for vt in symbols:
        code, venue = vt.rsplit(".", 1)
        history.daily[vt] = {}
        history.hourly[vt] = {}
        for n in range(-120, 6):
            day = START + timedelta(days=n)
            price = 100 + n * 0.1
            history.daily[vt][day] = BarData(
                symbol=code,
                exchange=Exchange(venue),
                gateway_name="mock",
                datetime=datetime.combine(day, time.min, rules.tz),
                open_price=price,
                high_price=price + 0.5,
                low_price=price - 0.5,
                close_price=price,
                volume=10,
            )
        for slots in sessions.values():
            for slot in slots:
                history.hourly[vt][slot.start] = BarData(
                    symbol=code,
                    exchange=Exchange(venue),
                    gateway_name="mock",
                    datetime=slot.start,
                    open_price=102,
                    low_price=102,
                    high_price=102,
                    close_price=102,
                    volume=10,
                )
    history.quality = [
        dict(
            market=rules.code,
            symbol=symbols[0],
            interval="1h",
            expected=10,
            valid=10,
            coverage=1,
            longest_gap_days=0,
            status="OK",
            notes="",
            missing="",
            action="",
        )
    ]
    return history


def test_matrix_cartesian_parameters_and_explicit_pairs() -> None:
    raw = raw_matrix()
    raw["strategies"]["long"] = {"name": "turtle", "entry_window": 165}
    cfg = parse_config(raw)
    assert len(cfg.experiments) == 9 and cfg.warmup == 165
    raw["pairs"] = [["mom20", "ma10_30"], ["all", "turtle"]]
    subset = parse_config(raw)
    assert subset.warmup == 120
    assert [e.key for e in subset.experiments] == ["mom20__ma10_30", "all__turtle"]
    assert parse_config(subset.raw).experiments == subset.experiments


@pytest.mark.parametrize(
    "changes",
    [
        {"pairs": []},
        {"pairs": [["all", "typo"]]},
        {"pairs": [["all", "turtle"], ["all", "turtle"]]},
        {"selectors": {"../bad": {"name": "fixed"}}},
        {"selectors": {"unknown": {"name": "unknown"}}},
        {"strategies": {"bad": {"name": "dual_ma", "fast": 30, "slow": 30}}},
        {"selectors": {"bad": {"name": "momentum", "frequency": "yearly"}}},
        {"selectors": {"bad": {"name": "momentum", "top_n": 0}}},
        {"selectors": {"bad": {"name": "low_volatility", "lookback": 1}}},
        {"selectors": {"bad": {"name": "near_high", "top_n": -1}}},
        {"strategy": {"name": "turtle"}},
    ],
)
def test_invalid_matrix(changes: dict) -> None:
    with pytest.raises(ValueError):
        parse_config(raw_matrix() | changes)


def test_no_lookahead_weekly_and_stale_candidates() -> None:
    h = sample(MARKETS["US"], [B, A])
    momentum = MomentumSettings(lookback=2, top_n=1)
    h.daily[B][START].close_price = 150
    h.daily[B][date(2026, 6, 22)].close_price = 60
    daily = build_schedule(momentum, h)
    # June 19 is a holiday. June 22 must see June 18, not its own closing price.
    assert daily[START].symbols == (A,)
    monday = date(2026, 6, 22)
    assert daily[monday].as_of == START and daily[monday].symbols == (B,)
    assert daily[END].symbols == (A,)
    weekly = build_schedule(
        MomentumSettings(lookback=2, top_n=1, frequency="weekly"), h
    )
    assert list(weekly) == [START, monday]
    del h.daily[B][START]
    assert build_schedule(momentum, h)[monday].symbols == (A,)
    assert build_schedule(TrendSettings(fast=2, slow=3), h)[monday].symbols == (A,)


@pytest.mark.parametrize("method", ["low_volatility", "near_high"])
def test_rankings_are_deterministic_and_use_completed_bars(method: str) -> None:
    h = sample(MARKETS["US"], [B, A])
    settings = RankSettings(method, lookback=2, top_n=1)
    assert build_schedule(settings, h)[START].symbols == (A,)
    # Last completed period: A has more volatile returns and is further from its high.
    day = START - timedelta(days=1)
    h.daily[A][day].close_price = 90
    h.daily[A][day].low_price = 89
    h.daily[B][START].high_price = 200
    h.daily[B][START].close_price = 50
    h.daily[B][START].low_price = 49
    schedule = build_schedule(settings, h)
    assert schedule[START].symbols == (B,)
    assert schedule[date(2026, 6, 22)].symbols == (A,)
    del h.daily[B][day]
    assert build_schedule(settings, h)[START].symbols == (A,)


def test_dual_ma_sizing_uses_own_parameters() -> None:
    h = sample(MARKETS["US"], [A])
    stamp = h.sessions[START][0]
    bars = list(h.daily[A].values())
    ctx = Context(h.hourly[A][stamp.start], stamp.end, bars, 100000, 100)
    strategy = DualMA(DualMASettings(risk_per_trade=0.02, stop_atr_multiple=4))
    signal = strategy.on_bar(ctx)
    assert (
        signal
        and signal.risk == 2000
        and signal.requested == 500
        and signal.stop_distance == 4
    )
    for b in bars:
        b.close_price = 100
    assert strategy.on_bar(ctx) is None
    bars[119].close_price = 90
    sell = strategy.on_bar(
        Context(ctx.bar, ctx.closed_at, bars, 100000, 100, shares=100)
    )
    assert sell and sell.reason == "ma_bearish" and sell.side == "SELL"


def test_leaving_pool_cancels_buys_but_keeps_exit_and_marks() -> None:
    rules = MARKETS["US"]
    h = sample(rules, [A, B])
    cfg = PortfolioConfig(rules, 100000, {A: 1, B: 1}, Execution(0, 0))
    first, second, *_ = h.sessions.values()
    for slot in first[:-1]:
        h.hourly[B][slot.start].close_price = 100
    h.hourly[A][second[0].start].close_price = 95
    schedule = {
        START: Selection(START, START - timedelta(days=1), (A, B)),
        second[0].start.date(): Selection(second[0].start.date(), START, ()),
    }
    result = replay(cfg, TurtleSettings(), h, schedule=schedule)
    buy, cancel, sell = result.orders
    assert (
        buy.filled > 0 and cancel.status == "CANCELLED" and cancel.reason == "left_pool"
    )
    assert sell.symbol == A and sell.time == second[1].start
    assert result.account.curve[len(first)]["market_value"] == 95 * buy.filled
    assert not result.account.positions


def test_batch_isolation_matching_and_partial_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = parse_config(raw_matrix())
    histories = {m.rules.code: sample(m.rules, list(m.lots)) for m in cfg.markets}
    prepare = Mock(side_effect=lambda c, m, *args: histories[m.rules.code])
    schedules = Mock(wraps=build_schedule)
    monkeypatch.setattr(cli, "prepare", prepare)
    monkeypatch.setattr(batch, "build_schedule", schedules)
    directory, ok = cli.execute(cfg, "backtest", tmp_path, tmp_path)
    assert ok and prepare.call_count == 3 and schedules.call_count == 9
    with (directory / "comparison.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 18
    assert len({(r["market"], r["combination"]) for r in rows}) == 18
    for m in cfg.markets:
        code = m.rules.code
        baseline = replay(m, TurtleSettings(), histories[code])
        root = directory / code
        assert (root / "selections_mom20.csv").is_file()
        with (root / "all__turtle" / "summary.json").open() as f:
            assert json.load(f)["final_equity"] == baseline.account.equity
        sub = [r for r in rows if r["market"] == code]
        by_key = {r["combination"]: float(r["return_pct"]) for r in sub}
        for r in sub:
            assert float(r["selector_delta_return_pct"]) == pytest.approx(
                float(r["return_pct"]) - by_key["all__" + r["strategy"]]
            )
            assert float(r["strategy_delta_return_pct"]) == pytest.approx(
                float(r["return_pct"]) - by_key[r["selector"] + "__turtle"]
            )
            assert (root / r["combination"] / "signals.csv").exists()
    report = (directory / "report.html").read_text(encoding="utf-8")
    assert "18 次回测" in report and "<script src=" not in report
    histories["HK"].quality[0]["status"] = "BLOCKED"
    subset = parse_config(
        raw_matrix() | {"pairs": [["all", "turtle"], ["mom20", "ma10_30"]]}
    )
    second, ok = cli.execute(subset, "backtest", tmp_path, tmp_path)
    assert not ok and not (second / "HK").exists()
    with (second / "comparison.csv").open(encoding="utf-8-sig") as stream:
        restricted = list(csv.DictReader(stream))
    assert len(restricted) == 4
    assert (
        restricted[1]["selector_delta_return_pct"]
        == restricted[1]["strategy_delta_return_pct"]
        == ""
    )
    for code in ["CN", "US"]:
        for e in subset.experiments:
            assert (directory / code / e.key / "orders.csv").read_bytes() == (
                second / code / e.key / "orders.csv"
            ).read_bytes()
