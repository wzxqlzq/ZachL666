"""PIT regressions: no external database, clock or network required."""

from dataclasses import replace
from datetime import date
import json

import duckdb
import pytest

from vnpy_research.analytics.benchmarks import benchmarks
from vnpy_research.config import (
    Execution,
    PortfolioConfig,
    TurtleSettings,
    parse_config,
)
from vnpy_research.data import History, Quote, Request, prepare
from vnpy_research.data.pit import Daily
from vnpy_research.engine import replay
from vnpy_research.governance.build import hashes
from vnpy_research.governance.membership import START, identity, publish_membership
from vnpy_research.governance.terminals import terms
from vnpy_research.markets import MARKETS
from vnpy_research.portfolio import UnresolvedTerminal
from vnpy_research.strategies import Context, Signal


A = "OLD.NASDAQ"
B = "NEW.NASDAQ"
FIRST, BUY, END, PAY = (date(2024, 1, i) for i in range(2, 6))


def test_renames_reuse_and_reentry(tmp_path):
    assert identity("FB", START) == identity("META", FIRST)
    assert identity("PCLN", START) == identity("BKNG", FIRST)
    assert identity("FOXA", date(2019, 3, 18)) != identity("FOXA", date(2019, 3, 19))
    snaps = {START: {A: "OLD"}, FIRST: {B: "NEW"}, END: {A: "OLD"}, PAY: {A: "RENAME"}}
    with pytest.raises(ValueError, match="Off-calendar"):
        publish_membership(tmp_path, "US", snaps, [FIRST, PAY])
    periods = publish_membership(tmp_path, "US", snaps, [FIRST, END, PAY])
    assert [
        (p["entry"], p["until"])
        for p in periods
        if p["symbol"] == A and not p["censored"]
    ] == [(START, FIRST), (END, PAY)]
    assert periods[-1]["ticker"] == "RENAME" and periods[-1]["censored"]


class RoundTrip:
    def on_bar(self, context: Context) -> Signal:
        side = "SELL" if context.shares else "BUY"
        return Signal(A, context.closed_at, side, "test", 10, 0, 1, 100, 10, 2, 1)


def timeline(price):
    rules = MARKETS["US"]
    sessions = {d: slots[:1] for d, slots in rules.sessions(FIRST, PAY).items()}
    daily = Daily(Request(A, rules, "1d", FIRST, PAY, {}))
    hist = History(
        pit=True,
        daily_only=True,
        daily={A: daily},
        sessions=sessions,
        terminals={END: {A}},
        settlements={PAY: {A: (price, "conversion_open_proxy")}},
    )
    for d, slots in sessions.items():
        # Even a stray price after termination must not be executable.
        daily.rows[d] = (10, 10, 10, 10, 100)
        hist.index[d] = Quote(slots[0].start, 10, 10, 10, 10, 100)
    return PortfolioConfig(rules, 100, {A: 1}, Execution(0, 0)), hist


def test_terminal_cancels_pending_order_waits_for_conversion():
    cfg, h = timeline(15)
    result = replay(cfg, TurtleSettings(), h, RoundTrip())
    assert [o.status for o in result.orders] == ["FILLED", "CANCELLED"]
    assert result.orders[-1].reason == "terminal"
    assert result.account.curve[2]["cash"] == 80
    assert result.account.curve[2]["stale"] == A
    assert not result.account.positions and result.account.cash == 110
    (trade,) = result.account.trades
    assert (
        trade["exit_time"].date() == PAY
        and trade["exit_reason"] == "conversion_open_proxy"
    )
    curve = benchmarks(cfg, h)
    assert curve[-2]["equal_weight_nav"] == 1
    assert curve[-1]["equal_weight_nav"] == 1.5
    assert curve[-1]["terminal_events"] == A + ":conversion_open_proxy"


def test_unknown_recovery_blocks_only_if_owned():
    cfg, h = timeline(None)
    with pytest.raises(UnresolvedTerminal):
        replay(cfg, TurtleSettings(), h, RoundTrip())
    with pytest.raises(UnresolvedTerminal):
        benchmarks(cfg, h)
    assert replay(cfg, TurtleSettings(), h).account.cash == 100
    for policy, expected in (("zero", 80), ("last_mark", 100)):
        scenario = replace(cfg, terminal_policy=policy)
        a = replay(scenario, TurtleSettings(), h, RoundTrip()).account
        assert a.cash == expected
        assert a.trades[0]["exit_reason"] == "terminal_assumption_" + policy
        assert benchmarks(scenario, h)[-1]["equal_weight_nav"] == int(
            policy == "last_mark"
        )


def test_conversion_uses_historical_adr_units(tmp_path):
    (tmp_path / "daily").mkdir()
    (tmp_path / "daily/AZN.csv").write_text("d,o\n2021-07-21,57.91\n2021-07-22,100\n")
    with duckdb.connect() as db:
        event = terms(db, tmp_path, "ALXN.NASDAQ", date(2021, 7, 21))
        assert event["recovery"] == pytest.approx(183.018213)
        assert terms(db, tmp_path, A, END)["recovery"] is None
        with pytest.raises(ValueError):
            terms(db, tmp_path, "ALXN.NASDAQ", date(2021, 7, 20))


def test_offline_pit_guards_and_halts(tmp_path):
    publish_membership(tmp_path, "US", {START: {A: "OLD"}, END: {B: "NEW"}}, [END])
    (tmp_path / "US_securities.csv").write_text(
        "symbol,first_bar,end_exclusive,settlement,recovery,terminal_type\n"
        f"{A},{FIRST},{END},{PAY},15,conversion_open_proxy\n"
        f"{B},{BUY},,,,censored\n"
    )
    for path in (
        "CN_securities.csv",
        "CN_membership.csv",
        "CN.parquet",
        "us_actions.csv",
        "US_liquidations.csv",
        "cn_actions.csv",
    ):
        (tmp_path / path).touch()
    with duckdb.connect() as db:
        db.execute(
            """copy (select symbol,d,10 o,10 h,10 l,10 c,v,quality from (values
            (?,?::date,100,'matched'),(?,?,0,'suspended'),
            (?,?,100,'matched'),(?,?,100,'matched'),(?,?,100,'matched')
        ) t(symbol,d,v,quality)) to ? (format parquet)""",
            [A, FIRST, A, BUY, B, BUY, B, END, B, PAY, str(tmp_path / "US.parquet")],
        )
    release = dict(
        schema=4,
        files=hashes(tmp_path, "*.*"),
        markets={"US": dict(first=str(FIRST), last=str(PAY), index="NDX")},
    )
    (tmp_path / "manifest.json").write_text(json.dumps(release))
    spec = dict(currency="USD", initial_cash=100, universe_csv="US_membership.csv")
    raw = dict(
        name="tiny", start=str(FIRST), end=str(PAY), interval="1d", markets={"US": spec}
    )
    cfg = parse_config(raw, base=tmp_path)
    (market,) = cfg.markets
    h = prepare(cfg, market, tmp_path, False)
    assert h.pit and not h.blocked
    assert market.eligible(BUY) == (A,) and market.eligible(END) == (B,)
    assert BUY not in h.daily[A] and BUY in h.daily[B]
    assert h.terminals == {END: {A}}
    assert h.settlements == {PAY: {A: (15, "conversion_open_proxy")}}
    with pytest.raises(ValueError, match="exact released"):
        prepare(cfg, replace(market, membership={}), tmp_path, False)
    with pytest.raises(ValueError, match="release bounds"):
        prepare(replace(cfg, end=date(2024, 1, 8)), market, tmp_path, False)
    with pytest.raises(ValueError, match="terminal_policy"):
        parse_config(
            dict(raw, markets={"US": dict(spec, terminal_policy="ignore")}),
            base=tmp_path,
        )
    (tmp_path / "us_actions.csv").write_text("tampered")
    with pytest.raises(ValueError, match="integrity"):
        prepare(cfg, market, tmp_path, False)


def test_late_distributions_only_follow_actual_holder():
    from vnpy_research.analytics import summarize

    cfg, h = timeline(0)
    h.settlements = {END: {A: (0, "liquidation_paid_only")}}
    h.liquidations = {BUY: {A: 5}, PAY: {A: 2.5}}
    result = replay(cfg, TurtleSettings(), h, RoundTrip())
    assert result.account.curve[2]["equity"] == 80
    assert result.account.cash == 85
    assert result.account.trades[0]["dividends"] == 5
    assert result.account.ledger[0]["day"] == PAY
    assert summarize(result)["realized_pnl"] == -15
    assert replay(cfg, TurtleSettings(), h).account.cash == 100
    assert benchmarks(cfg, h)[-1]["equal_weight_nav"] == 0.25


def test_cancelled_equity_is_a_verified_zero_not_missing(tmp_path):
    with duckdb.connect() as db:
        event = terms(db, tmp_path, "QRTEA.NASDAQ", date(2026, 4, 24))
    assert (
        event["recovery"] == 0 and event["terminal_type"] == "bankruptcy_cancellation"
    )
    assert event["settlement"] == date(2026, 8, 6)


def test_benchmark_cannot_buy_suspended_stock_after_index_exit():
    cfg, h = timeline(None)
    h.terminals.clear()
    h.settlements.clear()
    h.daily[A].rows.pop(FIRST)
    market = replace(cfg, membership={FIRST: (A,), BUY: (B,)}, lots={A: 1, B: 1})
    assert all(row["equal_weight_cash"] == 100 for row in benchmarks(market, h))


def test_selector_sees_only_prior_eligible_history_and_skips_terminated_names():
    from vnpy_research.config import FixedSettings
    from vnpy_research.selectors import build_schedule

    cfg, h = timeline(15)
    h.daily[A].rows[date(2023, 12, 29)] = (9, 9, 9, 9, 100)
    h.daily[B] = Daily(Request(B, cfg.rules, "1d", FIRST, PAY, {}))
    market = replace(cfg, membership={FIRST: (A,), END: (A, B)}, lots={A: 1, B: 1})
    schedule = build_schedule(FixedSettings(), h, market=market)
    assert schedule[FIRST].symbols == (A,)
    assert schedule[END].symbols == (B,)
    assert all(item.as_of < item.effective for item in schedule.values())
