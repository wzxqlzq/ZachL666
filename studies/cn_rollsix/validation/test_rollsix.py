from datetime import datetime
from types import SimpleNamespace
import pytest
from vnpy.alpha import AlphaLab
from vnpy.trader.constant import Exchange
from vnpy.trader.object import BarData

from studies.cn_rollsix.strategies.rollsix import levels, WilderATR
from studies.cn_rollsix.strategies.ladders import LadderEngine, PLANS, prices
from studies.cn_rollsix.strategies.engine import StockEngine, auction_cap
from studies.cn_rollsix.experiments.data import ENDS, Session
from studies.cn_rollsix.experiments.report import next_open
from studies.cn_rollsix.validation.audit import audit

DAYS = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
NORMAL = (10, 10.10, 9.90, 10)
FLAT = (10, 10, 10, 10)


def bar(when, ohlc):
    o, h, low, c = ohlc
    return BarData(
        gateway_name="test",
        exchange=Exchange.SSE,
        symbol="601288",
        datetime=when,
        open_price=o,
        high_price=h,
        low_price=low,
        close_price=c,
        volume=1_000_000,
    )


def simulate(
    path, changes, case="rollsix", count=2, signals=None, daily=False, plan=None
):
    a = SimpleNamespace(
        symbol="601288.SSE",
        start=DAYS[1],
        capital=100000,
        atr_n=1,
        daily_atr=daily,
        atr_parameter=1,
        atr_offset=0,
        step=0.5,
    )
    lab = AlphaLab(str(path))
    lab.add_contract_setting(a.symbol, 0, 0, 1, 0.01)
    rules = SimpleNamespace(
        max_qty=lambda *_: 1000000,
        buy_lots=lambda s, n: n // 100 * 100,
        costs=lambda *_: dict(commission=5, transfer=0, stamp=0, total=5),
    )
    sessions, bars = {}, []
    for i, day in enumerate(DAYS[:count]):
        sessions[day] = Session(
            10, 9, 11, 10, 0.1 if i == 2 else 0, 10.25 + i * 0.1, 9.75
        )
        for j, t in enumerate(ENDS):
            data = changes.get((i, j), NORMAL if i == 0 or j == 0 else FLAT)
            bars.append(bar(datetime.fromisoformat(day + " " + t), data))
    if plan is None:
        e = StockEngine(lab, a, rules, bars, sessions, case, signals=signals)
    else:
        e = LadderEngine(
            lab, a, rules, bars, sessions, case, signals=signals, plan=PLANS[plan]
        )
    e.run_backtesting()
    audit(e)
    return e


def test_pine_atr_seed_gaps_and_preview():
    atr = WilderATR(2)
    assert atr.push(bar(None, (2, 3, 1, 2))) is None
    assert atr.push(bar(None, (5, 6, 5, 5))) == 3
    assert atr.preview(6, 5) == 2
    assert atr.preview(7, 5) == 2.5
    assert atr.push(bar(None, (5, 7, 5, 6))) == 2.5


def test_crossed_levels_and_rounding():
    assert levels(10, 0.2, 0.5) == {"avg_buy": (9.9, 10.2), "l_buy": (9.8, 10.1)}
    assert levels(2.905, 0.013, 0.5) == {"avg_buy": (2.89, 2.92), "l_buy": (2.89, 2.92)}


def test_first_and_final_bars_cannot_fill(tmp_path):
    e = simulate(tmp_path, {(1, 7): (10, 10, 9.6, 10)})
    assert not e.fills
    assert {r["ended"].strftime("%H:%M") for r in e.tickets.values()} == {"14:30"}


def test_late_fill_cancels_other_orders(tmp_path):
    e = simulate(tmp_path, {(1, 6): (10, 10, 9.7, 10)})
    assert [f["leg"] for f in e.fills] == ["avg_buy"]


def test_buy_lock_simultaneous_exit_and_reentry(tmp_path):
    e = simulate(
        tmp_path, {(1, 1): (9.7, 10.6, 9.7, 10), (2, 1): (10.5, 10.5, 9.5, 10)}, count=3
    )
    assert [f["side"] for f in e.fills] == ["BUY", "BUY", "SELL", "SELL", "BUY", "BUY"]
    assert all(f["price"] == 9.7 for f in e.fills[:2])
    assert e.fills[2]["tick"] == e.fills[3]["tick"] < e.fills[4]["tick"]
    assert e.ledger[1]["dividend"] == e.ledger[0]["shares"] * 0.1
    assert e.strategy.boxes[-1]["before"] == ""
    assert min(f["cash"] for f in e.fills) >= 0


def test_buy_does_not_refresh_an_existing_order(tmp_path):
    e = simulate(tmp_path, {(1, 1): (10, 10, 9.9, 10), (1, 2): (10, 10, 9.8, 10)})
    assert [f["price"] for f in e.fills] == [9.9, 9.8]
    assert len(e.strategy.boxes) == 1


def test_strict_touch_gap_and_repricing(tmp_path):
    changes = {(1, 1): (10, 10, 9.9, 10)}
    e = simulate(tmp_path, changes, "through")
    assert not e.fills
    changes[(1, 1)] = (10, 10, 9.89, 10)
    e = simulate(tmp_path, changes, "through")
    assert e.fills[0]["price"] == 9.9


def test_single_low_literal_and_paired_versions(tmp_path):
    changes = {
        (1, 1): (10, 10, 9.9, 10),
        (2, 1): (9.7, 10.6, 9.7, 10),
        (3, 1): (10.7, 10.7, 10, 10),
    }
    literal = simulate(tmp_path, changes, count=4)
    corrected = simulate(tmp_path, changes, case="by_id", count=4)
    assert literal.ledger[-1]["legs"] == "l_buy"
    assert corrected.ledger[-1]["legs"] == ""
    assert corrected.fills[-1]["day"] == DAYS[3]


def test_next_open_is_lagged_and_guard_is_price_cap(tmp_path):
    signals = next_open(
        [
            dict(day=d, legs=leg)
            for d, leg in zip(DAYS[1:], ["avg_buy", "", ""], strict=True)
        ]
    )
    assert DAYS[1] not in signals and signals[DAYS[2]] == (["avg_buy"], [])
    changes = {(2, 0): (10.21, 10.21, 10, 10)}
    e = simulate(tmp_path, changes, "auction", 3, signals)
    g = simulate(tmp_path, changes, "guard02", 3, signals)
    assert e.fills[0]["price"] == 10.21 and not g.fills
    assert next(iter(g.tickets.values()))["status"] == "above_bid"
    assert auction_cap("guard02", Session(3.49, 3, 4, 3.5, 0)) == 3.55
    with pytest.raises(ValueError):
        auction_cap("bad", e.session)


def test_daily_atr_uses_previous_close(tmp_path):
    e = simulate(tmp_path, {}, count=3, daily=True)
    assert [b["atr"] for b in e.strategy.boxes] == pytest.approx([0.5, 0.6])


def test_auction_does_not_use_open_for_sizing(tmp_path):
    signals = {DAYS[1]: (["avg_buy", "l_buy"], [])}
    a = simulate(tmp_path, {}, "auction", 2, signals)
    b = simulate(tmp_path, {(1, 0): (11, 11, 11, 11)}, "auction", 2, signals)
    assert [t["shares"] for t in a.tickets.values()] == [
        t["shares"] for t in b.tickets.values()
    ]
    assert not b.fills and len(a.fills) == 2


def test_after_sale_uses_only_the_range_so_far(tmp_path):
    def run(low):
        e = simulate(
            tmp_path,
            {(1, 1): (10, 10, 9.9, 10), (2, 1): (10.3, 10.4, low, 10)},
            count=3,
        )
        return [b["atr"] for b in e.strategy.boxes if b["reason"] == "sell"]

    a, b = run(9.9), run(9.5)
    assert len(a) == 1 and a == b


def test_sell_requires_one_more_fen_but_fills_at_limit(tmp_path):
    changes = {(1, 1): (10, 10, 9.89, 10)}
    setup = simulate(tmp_path, changes, "through", 3)
    ask = setup.strategy.boxes[-1]["h"]
    changes[2, 1] = (10, ask, 10, 10)
    touch = simulate(tmp_path, changes, "rollsix", 3)
    strict = simulate(tmp_path, changes, "through", 3)
    assert [f["side"] for f in touch.fills] == ["BUY", "SELL"]
    assert [f["side"] for f in strict.fills] == ["BUY"]
    changes[2, 1] = (10, round(ask + 0.01, 2), 10, 10)
    cross = simulate(tmp_path, changes, "through", 3)
    assert cross.fills[-1]["side"] == "SELL"
    assert cross.fills[-1]["price"] == ask


@pytest.mark.parametrize("scenario", ["rollsix", "through"])
def test_zero_slip_fee_applies_to_both_sides_and_reserve(tmp_path, scenario):
    e = simulate(tmp_path, {}, scenario)
    e.zero_slip_commission = 0.000084

    def costs(vt, day, side, n, px, commission, minimum):
        assert commission == 0.000084 and minimum == 5.0
        return dict(
            commission=max(minimum, n * px * commission), stamp=0, transfer=0, total=0
        )

    e.rules.costs = costs
    assert e.fee("BUY", 1000, 10)["commission"] == 5
    sale = e.fee("SELL", 50_000, 10)
    assert sale["commission"] == pytest.approx(42) and sale["slippage"] == 0
    e.bid("l_buy", 10, e.capital)
    assert list(e.tickets.values())[-1]["reserve"] == 50_005


def test_ladder_spacing_and_weight():
    assert len(PLANS) == 15
    for name, p in PLANS.items():
        assert sum(p.weights) + p.core == pytest.approx(
            1 / 3 if name == "hold33" else 1
        )
    assert prices(PLANS["three"], 10, 0.2, 1) == (9.9, 10.3)
    assert prices(PLANS["three"], 10, 0.2, 3) == (9.7, 10.1)
    assert prices(PLANS["cash"], 10, 0.2, 2) == (9.96, 10.04)
    assert prices(PLANS["percent"], 10, 0.2, 2) == (9.9, 10.1)
    assert prices(PLANS["floor"], 10, 0.2, 2, 11) == (9.8, 11.11)
    assert prices(PLANS["quick"], 10, 0.2, 2) == (9.8, 10.1)


@pytest.mark.parametrize("plan", ["three", "four", "heavy", "paired"])
def test_ladder_day_lock_and_multiple_orders(tmp_path, plan):
    e = simulate(tmp_path, {(1, 1): (9.5, 10.9, 9.4, 10)}, plan=plan)
    assert len(e.fills) == len(PLANS[plan].weights)
    assert all(f["side"] == "BUY" for f in e.fills)
    for f in e.fills:
        assert (
            f["shares"] * f["limit"]
            <= 100000 * PLANS[plan].weights[int(f["leg"][1:]) - 1]
        )


def test_rolling_reprices_at_each_fill(tmp_path):
    e = simulate(tmp_path, {(1, 1): (10, 10, 9.5, 10)}, plan="rolling")
    assert [f["price"] for f in e.fills] == [9.9, 9.8, 9.7]
    assert len({f["tick"] for f in e.fills}) == 3


def test_core_held_and_matches_passive_entry(tmp_path):
    changes = {(1, 1): (10, 10, 9.7, 10), (2, 1): (10.7, 10.7, 10, 10)}
    base = simulate(tmp_path, changes, count=3, plan="hold33")
    both = simulate(tmp_path, changes, count=3, plan="core")
    assert both.strategy.lots["core"] == base.strategy.lots["core"]
    assert len(base.fills) == 1 and any(f["side"] == "SELL" for f in both.fills)
    assert all(f["side"] == "BUY" for f in both.fills if f["leg"] == "core")


def test_adaptive_gap_and_cost_floor():
    from studies.cn_rollsix.strategies.adaptive import band, sell_limit

    assert band(3, 0.01, 3, "dynamic") == 0.02
    assert band(7, 0.03, 7, "dynamic") == 0.035
    assert band(7, 0.05, 6.8, "stretch") == pytest.approx(0.2)
    assert sell_limit(2.7, 3, 0.01, 0) == 3.03
    assert sell_limit(2.7, 3, 0.01, 0.1819) == 2.85
    assert sell_limit(3.021, 3, 0.01, 0.1819) == 3.03
    assert sell_limit(2.7, 3, 0, 0) == 2.7


def test_hysteresis_and_selector():
    from studies.cn_rollsix.strategies.adaptive import PRIMARY, EXTRA, regime

    assert len(PRIMARY) == 31 and len(EXTRA) == 12
    for previous in (False, True):
        assert regime([3] * 30, previous) is previous
        assert regime([3] * 20 + [3.1] * 10, previous)
        assert not regime([3] * 20 + [2.9] * 10, previous)
    with pytest.raises(ValueError):
        regime([3] * 29, True)


def test_mixed_gate_fixed_through_retouch(tmp_path):
    # A single resting buy touches twice, with no retrial of the coin at the retouch.
    from studies.cn_rollsix.strategies.adaptive import AdaptiveEngine
    from random import Random

    def replay(seed, low):
        src = simulate(tmp_path, {}, count=2)
        args = SimpleNamespace(
            symbol=src.vt,
            start=DAYS[1],
            capital=100000,
            atr_n=1,
            daily_atr=False,
            atr_parameter=1,
            atr_offset=0,
            step=0.5,
        )
        bars = list(src.history_data.values())
        for i in (9, 10):
            bars[i].low_price = low
        e = AdaptiveEngine(
            src.lab,
            args,
            src.rules,
            bars,
            src.sessions,
            "mix",
            key="original",
            seed=seed,
        )
        e.run_backtesting()
        audit(e)
        rng = Random(seed)
        assert [o["required_fen"] for o in e.tickets.values()] == [
            rng.getrandbits(1) for _ in e.tickets
        ]
        return e.fills

    # The second order is the shallow buy.
    assert len(replay(0, 9.90)) == 1
    assert not replay(1, 9.90)
    assert replay(1, 9.89)[0]["price"] == 9.9


def test_extra_keeps_sell_side_anchored():
    from studies.cn_rollsix.strategies.adaptive import levels_for_day

    assert levels_for_day(4, 0.03, 3.9, "bid") == pytest.approx((4, 0.1, 0.03))
    assert levels_for_day(4, 0.03, 3.9, "cap") == pytest.approx((3.9, 0.03, 0.03))
    assert levels_for_day(4, 0.03, 3.9, "stretch") == pytest.approx((4, 0.1, 0.1))
    assert levels_for_day(4, 0.03, 4.1, "cap") == pytest.approx((4, 0.03, 0.03))


def test_narrow_cap():
    from studies.cn_rollsix.strategies.adaptive import levels_for_day

    assert levels_for_day(3, 0.02, 2.9, "small") == pytest.approx((2.9, 0.0105, 0.0105))
    assert levels_for_day(3, 0.02, 2.9, "medium") == pytest.approx((2.9, 0.015, 0.015))
    assert levels_for_day(4, 0.05, 4.1, "small") == pytest.approx((4, 0.025, 0.025))
