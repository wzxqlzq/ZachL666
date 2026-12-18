"""Independent random draws and parity with the regular Turtle engine."""

from datetime import date, datetime, timedelta
import pytest

from vnpy_research.config import Execution, PortfolioConfig, TurtleSettings
from vnpy_research.data import History, Quote, Request, as_bar
from vnpy_research.data.actions import Action
from vnpy_research.engine import replay
from vnpy_research.markets import MARKETS
from vnpy_research.random_control import compare, draws, lockstep, read, seed_for
from vnpy_research.reporting import write_csv, write_json
from vnpy_research.selectors import Selection


def example():
    rules = MARKETS["US"]
    start = date(2024, 1, 2)
    end = date(2024, 1, 16)
    pool = tuple(s + ".NASDAQ" for s in "ABCDE")
    m = PortfolioConfig(
        rules, 10000, dict.fromkeys(pool, 1), Execution(), {start: pool}
    )
    h = History(
        daily_only=True,
        sessions={d: v[:1] for d, v in rules.sessions(start, end).items()},
    )
    for s in pool:
        req = Request(s, rules, "1d", start, end, {})
        bars = {}
        for d, x in zip(
            [start - timedelta(days=i) for i in (5, 4)] + list(h.sessions),
            [10, 10, 12, 13, 15, 17, 12, 8, 20, 21, 30, 15, 14, 13, 12],
            strict=False,
        ):
            bars[d] = as_bar(
                req,
                Quote(
                    datetime(d.year, d.month, d.day, tzinfo=rules.tz),
                    x,
                    x + 0.2,
                    x - 0.2,
                    x,
                    100,
                ),
            )
        h.daily[s] = bars
    return m, h, pool


def test_draws_no_lookahead_reproducible_and_removed_midweek():
    m, h, pool = example()
    start, second, third, *_ = h.sessions
    seeds = [seed_for(5, "US", i) for i in range(10)]
    assert seeds[0] != seed_for(5, "CN", 0)
    first = draws(m, h, seeds, 2)
    assert len({s[start].symbols for s in first}) > 1
    owned, other = first[0][start].symbols
    m.membership[second] = tuple(s for s in pool if s != owned)
    h.terminals[third] = {other}
    updated = draws(m, h, seeds, 2)
    assert first[0][start] == updated[0][start]
    assert updated[0][second].symbols == (other,)
    assert updated[0][third].symbols == ()
    assert updated == list(reversed(draws(m, h, seeds[::-1], 2)))
    for schedule in updated:
        for d, item in schedule.items():
            assert item.as_of < d
            assert len(set(item.symbols)) == len(item.symbols)
            assert set(item.symbols) <= set(m.eligible(d))
            if d >= third:
                assert other not in item.symbols
    with pytest.raises(ValueError, match="Not enough"):
        draws(m, h, seeds, 10)


def test_lockstep_equals_individual_trades_and_equity():
    m, h, pool = example()
    start, second, third, *_ = h.sessions
    h.actions[third] = [Action(pool[0], second, third, 0.95, cash=0.65, payment=third)]
    cfg = TurtleSettings(entry_window=2, exit_window=2, atr_window=1)
    plans = [
        {start: Selection(start, start - timedelta(days=4), symbols)}
        for symbols in [pool, pool[:1], pool[1:], ()]
    ]
    actual = list(lockstep(m, cfg, h, plans))
    assert actual[0].account.trades and actual[0].account.ledger
    for result, schedule in zip(actual, plans, strict=True):
        expected = replay(m, cfg, h, schedule=schedule)
        assert result == expected


def test_controls_use_strict_ranks_and_include_ties_in_upper_tail(tmp_path):
    write_json(
        tmp_path / "experiment.json",
        dict(
            runs=3,
            count=10,
            config=dict(markets={"US": {}}, selectors={"s": {"top_n": 10}}),
        ),
    )

    def metrics(n):
        return dict(
            return_pct=n,
            annualized_pct=n,
            max_drawdown_pct=n - 10,
            sharpe=n,
            average_usage_pct=n,
            fills=n,
            rejected=n,
        )

    write_csv(
        tmp_path / "US_trials.csv", [dict(seed=i, **metrics(i)) for i in (1, 2, 3)]
    )
    write_csv(
        tmp_path / "strategies.csv", [dict(market="US", selector="s", **metrics(2))]
    )
    compare(tmp_path, report=False)
    first = read(tmp_path / "comparison.csv")[0]
    assert int(first["random_below"]) == 1
    assert float(first["upper_tail_plus_one"]) == 0.75
    assert float(first["delta_median"]) == 0


def test_nested_paths_preserve_anchor_and_only_remove_midweek():
    from vnpy_research.breadth import nest, project

    pool = tuple(f"T{i:03}" for i in range(80))
    anchor = pool[10:20]
    ranked = nest(pool, anchor, "trial:week", 50)
    assert nest(pool, anchor, "trial:week", 50) == ranked
    assert len(set(ranked)) == 50
    assert set(ranked[:10]) == set(anchor)
    assert set(ranked[:5]) < set(anchor)
    assert set(ranked[:5]) != set(anchor[:5])
    with pytest.raises(ValueError):
        nest(pool, anchor + anchor, "x", 50)
    with pytest.raises(ValueError):
        nest(pool, anchor, "x", 81)
    d = date(2024, 1, 2)
    second = d + timedelta(days=1)
    cal = [
        (d, d - timedelta(days=1), pool, True),
        (second, d, tuple(s for s in pool if s != ranked[0]), False),
    ]
    for size in (5, 10, 20, 30, 50):
        schedule = project(cal, {d: ranked}, size)
        assert set(schedule[d].symbols) == set(ranked[:size])
        assert set(schedule[second].symbols) == set(ranked[1:size])


def profiles(pool, **override):
    from vnpy_research.config import parse_config

    return parse_config(
        dict(
            name="breadth",
            start="2024-01-02",
            end="2024-01-16",
            interval="1d",
            markets={
                "US": dict(initial_cash=10000, currency="USD", symbols=list(pool))
            },
            selectors={
                name: dict(name=name, frequency="weekly", lookback=2, top_n=5)
                for name in ("momentum", "low_volatility", "near_high")
            }
            | {"trend": dict(name="trend", frequency="weekly", fast=2, slow=3, top_n=5)}
            | override,
            strategies={"turtle": dict(name="turtle")},
        )
    )


def test_width_plans_match_standalone_and_trend_respects_cap():
    from dataclasses import replace
    from vnpy_research.breadth import strategy_plans
    from vnpy_research.config import TrendSettings
    from vnpy_research.selectors import Trend, build_schedule

    m, h, pool = example()
    start, second, *_ = h.sessions
    m.membership[second] = pool[1:]
    h.daily[pool[-1]][start].close_price = 13
    cfg = profiles(pool)
    schedules = strategy_plans(cfg, m, h)
    for e in cfg.experiments:
        expected = build_schedule(e.selector, h, market=m)
        actual = schedules[e.selector_id, 5]
        assert {d: set(s.symbols) for d, s in actual.items()} == {
            d: set(s.symbols) for d, s in expected.items()
        }
    snapshot = {s: list(h.daily[s].values())[:3] for s in pool}
    settings = TrendSettings(fast=2, slow=3)
    assert Trend(settings).select(start, snapshot) == pool
    assert Trend(replace(settings, top_n=1)).select(start, snapshot) == (pool[-1],)
    assert Trend(replace(settings, top_n=2)).select(
        start, {pool[0]: snapshot[pool[0]]}
    ) == (pool[0],)
    with pytest.raises(ValueError, match="positive"):
        profiles(pool, trend=dict(name="trend", top_n=0))


def test_score_strict_wins_including_negative_drawdown():
    from vnpy_research.breadth import score

    metrics = dict(return_pct=5, max_drawdown_pct=-10, sharpe=None)
    result = score(
        metrics,
        [
            dict(return_pct=x, max_drawdown_pct=y, sharpe=0.2)
            for x, y in [(5, -15), (5, -10), (4, -20)]
        ],
    )
    assert result["return_pct_wins"] == 1
    assert result["return_pct_delta"] == 0
    assert result["max_drawdown_pct_wins"] == 2
    assert result["max_drawdown_pct_delta"] == 5
    assert result["sharpe_wins"] is None


def test_segment_preserves_boundary_and_strict_ranks(tmp_path):
    from vnpy_research.breadth import split_controls, split_score

    rows = [
        {"day": "2021-12-30", "1": 90, "2": 105},
        {"day": "2021-12-31", "1": 110, "2": 120},
        {"day": "2022-01-03", "1": 132, "2": 108},
    ]
    write_csv(tmp_path / "US_5_equity.csv", rows)
    controls = split_controls(tmp_path, "US", 5, 100)
    assert controls[0] == pytest.approx((10, 20))
    assert controls[1] == pytest.approx((20, -10))
    curve = [dict(time=date.fromisoformat(row["day"]), equity=row["1"]) for row in rows]
    scores = split_score(curve, 100, controls)
    assert scores["pre2022_wins"] == 0
    assert scores["since2022_wins"] == 1


def test_frozen_baseline_blocks_invalid_reuse(tmp_path, monkeypatch):
    from vnpy_research import breadth

    _, _, pool = example()
    cfg = profiles(pool)
    data, root = tmp_path / "data", tmp_path / "baseline"
    data.mkdir()
    root.mkdir()
    release = {"schema": 4}
    write_json(data / "manifest.json", release)
    manifest = root / "manifest.json"
    files = {}
    for name in [
        "US_rankings",
        *(f"US_{n}_{kind}" for n in breadth.SIZES for kind in ("equity", "trials")),
    ]:
        path = root / (name + ".csv")
        write_csv(path, [dict(trial=1)])
        files[path.name] = breadth.digest(path)
    write_json(
        manifest,
        dict(
            version=breadth.VERSION,
            anchor=breadth.ANCHOR_SHA256,
            sizes=breadth.SIZES,
            experiment=dict(config=cfg.raw, release=release, runs=100),
            files=files,
        ),
    )
    with pytest.raises(ValueError, match="modified"):
        breadth.verify(cfg, data, root)
    monkeypatch.setattr(breadth, "MANIFEST_SHA256", breadth.digest(manifest))
    breadth.verify(
        profiles(pool, extra=dict(name="momentum", frequency="weekly", lookback=25)),
        data,
        root,
    )
    changed = profiles(pool)
    changed.raw["markets"]["US"]["initial_cash"] *= 2
    with pytest.raises(ValueError, match="account"):
        breadth.verify(changed, data, root)
    with pytest.raises(ValueError, match="weekly"):
        breadth.verify(
            profiles(pool, extra=dict(name="momentum", frequency="daily")), data, root
        )
    write_csv(root / "US_10_trials.csv", [dict(trial=2)])
    with pytest.raises(ValueError, match="Corrupt"):
        breadth.verify(cfg, data, root)
