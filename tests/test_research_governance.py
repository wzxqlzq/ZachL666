"""Offline regression tests for reconciliation, release integrity and paired reports."""

from dataclasses import replace
from datetime import date, datetime, timedelta
import json
from pathlib import Path

import polars as pl
import pytest

from vnpy_research.cli import execute
from vnpy_research.config import load_config
from vnpy_research.data import HistoryStore, Quote, Request
from vnpy_research.governance.build import build, hashes
from vnpy_research.governance.comparison import compare, pair_rows, read
from vnpy_research.governance.reconcile import aggregate, daily, factor, recover
from vnpy_research.markets import MARKETS
from vnpy_research.reporting import write_csv, write_json

US = MARKETS["US"]
STAMP = datetime(2024, 12, 23, tzinfo=US.tz)
SYMBOL = "AAPL.NASDAQ"
OLD = Quote(STAMP, 10, 11, 9, 10, 100, dividend=0.2)
RAW = [20, 22, 18, 21, 50]


def test_daily_reconciles_only_corroborated_full_sessions():
    ex = date(2024, 12, 24)
    splits = {ex: 2.0}
    assert factor(SYMBOL, ex, splits) == 1
    assert daily(SYMBOL, STAMP, None, RAW, splits) is None
    recovered = daily(SYMBOL, STAMP, None, RAW, splits, RAW)
    assert recovered and (recovered.close, recovered.volume, recovered.factor) == (
        10.5,
        100,
        0.5,
    )
    assert recovered.quality == "filled_daily"
    zero = replace(OLD, volume=0)
    q = daily(SYMBOL, STAMP, zero, RAW, splits, RAW)
    assert q and q.quality == "replaced_zero" and q.dividend == 0.2
    q = daily(SYMBOL, STAMP, zero, None, splits)
    assert q and q.quality == "no_trade"
    q = daily(SYMBOL, STAMP, OLD, RAW, splits, RAW)
    assert q and q.quality == "confirmed_close" and q.close == 10.5
    for other in [None, [20, 22, 18, 20, 50], [20, 22, 18, 21, 10]]:
        q = daily(SYMBOL, STAMP, OLD, RAW, splits, other)
        assert q and q.quality == "close_conflict" and q.close == OLD.close
    partial = [20, 22, 18, 21, 15]
    q = daily(SYMBOL, STAMP, OLD, partial, splits, partial)
    assert q and q.quality == "close_conflict"
    assert daily(SYMBOL, STAMP, None, [20, 15, 18, 20, 50], splits, RAW) is None
    with pytest.raises(ValueError, match="unknown split"):
        daily(SYMBOL, STAMP, replace(OLD, split=1), RAW, {})


def test_price_basis_and_index_bounds():
    before = STAMP.replace(year=2021)
    q = daily("00700.SEHK", before, replace(OLD, stamp=before), None, {})
    assert q and q.dividend == pytest.approx(0.2 * 0.921856449)
    assert factor("600030.SSE", date(2022, 1, 27), {}) == 1
    assert factor("600030.SSE", date(2022, 1, 26), {}) == pytest.approx(0.942801169)
    q = daily("SP500", STAMP, OLD, [10.25], {})
    assert q and q.close == 10.25 and q.quality == "official_close"
    q = daily("SP500", STAMP, OLD, [11.25], {})
    assert q and q.close == 10 and q.quality == "close_conflict"
    q = daily("HSI", STAMP, OLD, RAW, {}, RAW)
    assert q and q.close == 21 and q.volume == 100
    with pytest.raises(ValueError, match="Invalid CSI"):
        daily("CSI300", STAMP, OLD, [11, 10, 9, 10, 0], {})
    raw = [10, 12, 9, 10, 100]
    disrupted = datetime(2023, 1, 24, tzinfo=US.tz)
    q = daily("KO.NYSE", disrupted, replace(OLD, stamp=disrupted), raw, {}, raw)
    assert q and q.high == 11 and q.quality == "auction_conflict"
    q = daily(SYMBOL, STAMP, replace(OLD, open=10.00001), raw, {}, raw)
    assert q and q.high == 12 and q.open == 10.00001


def test_intraday_requires_complete_real_observations():
    d = date(2024, 12, 24)
    slots = MARKETS["HK"].sessions(d, d + timedelta(days=3))[d]
    first, _, tail = slots
    day = Quote(first.start, 10, 12, 8, 10, 100)
    a = [10, 12, 9, 11, 30]
    b = [11, 11, 8, 10, 20]
    points = {first.start.isoformat(): a}
    assert aggregate(first, points) is None
    points[(first.start + timedelta(minutes=30)).isoformat()] = b
    q = recover(first, {}, points, day, True, 0)
    assert (
        q
        and q.quality == "filled_30m"
        and q.volume == 50
        and q.low == 8
        and q.high == 12
    )
    assert recover(first, {}, points, replace(day, high=11), True, 0) is None
    assert (
        recover(first, {first.start.isoformat(): [10, 12, 9, 11, 0]}, {}, day, True, 0)
        is None
    )
    late = {(tail.end + timedelta(minutes=6)).isoformat(): b}
    for half, volume, close in [(False, 80, 10), (True, 79, 10), (True, 80, 11)]:
        assert recover(tail, late, {}, replace(day, close=close), half, volume) is None
    q = recover(tail, late, {}, day, True, 80)
    assert (
        q and q.quality == "relabeled_tail" and q.stamp == tail.start and q.volume == 20
    )


def test_store_mixed_schema_and_duplicates(tmp_path: Path):
    store = HistoryStore(tmp_path)
    req = Request(SYMBOL, US, "1d", STAMP.date(), date(2025, 1, 3), {})
    path = store.directory(req) / "2024.parquet"
    path.parent.mkdir(parents=True)
    row = dict(
        stamp=int(STAMP.timestamp()),
        open=10,
        high=11,
        low=9,
        close=10,
        volume=100,
        dividend=0.2,
        split=0,
    )
    pl.DataFrame([row]).write_parquet(path)
    nxt = datetime(2025, 1, 2, tzinfo=US.tz)
    store.merge(req, [replace(OLD, stamp=nxt, source="local", quality="matched")])
    quotes = store.read(req)
    assert quotes[STAMP] == OLD
    assert (
        quotes[nxt].source == "local"
        and quotes[nxt].quality == "matched"
        and quotes[nxt].updated_at
    )
    store.merge(req, [replace(OLD, stamp=STAMP + timedelta(days=1), source="new")])
    assert store.read(req)[STAMP] == OLD
    pl.DataFrame([row, row]).write_parquet(path)
    with pytest.raises(ValueError, match="Duplicate"):
        store.read(req)


def test_isolated_build_and_corruption_detection(tmp_path: Path):
    raw, refs, target = (tmp_path / name for name in ("raw", "refs", "target"))
    refs.mkdir()
    store = HistoryStore(raw)
    first = STAMP.date()
    last = date(2024, 12, 26)
    req = Request(SYMBOL, US, "1d", first, last, {})
    hours = replace(req, interval="1h")
    end = STAMP.replace(day=26)
    store.merge(req, [OLD, replace(OLD, stamp=end, volume=0)])
    slot = US.sessions(first, last)[first][0]
    store.merge(hours, [replace(OLD, stamp=slot.start, dividend=0)])
    initial = hashes(raw, "*/*/*/*.parquet")
    evidence = dict(market="US", symbol=SYMBOL, url="test", retrieved="offline")
    days = {str(d): [10, 11, 9, 10, 100] for d in US.sessions(first, last)}
    for part in ("1d", "check"):
        write_json(refs / f"{SYMBOL}.{part}.json", dict(evidence, days=days))
    key = (slot.start + timedelta(hours=1)).isoformat()
    write_json(
        refs / f"{SYMBOL}.1h.json", dict(evidence, points={key: [10, 11, 9, 10, 20]})
    )
    build(raw, refs, target)
    assert initial == hashes(raw, "*/*/*/*.parquet")
    released = HistoryStore(target)
    assert [q.quality for q in released.read(req).values()] == [
        "matched",
        "filled_daily",
        "replaced_zero",
    ]
    assert [q.quality for q in released.read(hours).values()] == [
        "original",
        "filled_hour",
    ]
    assert read(target / "actions.csv")[0]["cash_after"] == "0.2"
    assert any(x["reason"] == "missing_tail" for x in read(target / "changes.csv"))
    manifest = json.loads((target / "manifest.json").read_text())
    assert manifest["inputs"] == initial and manifest["partitions"] == hashes(
        target, "*/*/*/*.parquet"
    )
    with pytest.raises(FileExistsError):
        build(raw, refs, target)
    with pytest.raises(ValueError, match="separate"):
        build(raw, refs, raw / "copy")
    cfg = load_config(Path(__file__).parents[1] / "examples" / "long_daily.json")
    released.merge(req, [replace(OLD, volume=999)])
    with pytest.raises(ValueError, match="integrity"):
        execute(cfg, "backtest", target, tmp_path / "runs")
    days[str(first)] = [1, 1, 1, 1, 1]
    write_json(refs / f"{SYMBOL}.1d.json", dict(evidence, days=days))
    with pytest.raises(ValueError, match="basis mismatch"):
        build(raw, refs, tmp_path / "failed")
    assert not (tmp_path / "failed").exists()


def test_comparison_checks_config_pairs_and_each_fill(tmp_path: Path):
    before, after = tmp_path / "before", tmp_path / "after"
    cfg = dict(
        name="example",
        start="2024-12-23",
        end="2024-12-26",
        interval="1d",
        markets={"US": {}},
        pairs=[["all", "turtle"]],
    )
    key = "all__turtle"
    for i, folder in enumerate([before, after]):
        path = folder / "US" / key
        path.mkdir(parents=True)
        write_json(folder / "config.json", cfg)
        write_csv(
            folder / "comparison.csv",
            [
                dict(
                    market="US",
                    combination=key,
                    return_pct=i,
                    max_drawdown_pct=-i,
                    fills=1,
                )
            ],
        )
        write_csv(
            path / "orders.csv",
            [
                dict(
                    symbol=SYMBOL,
                    time=str(STAMP),
                    side="BUY",
                    filled=10 + i,
                    fill_price=10,
                    status="FILLED",
                )
            ],
        )
    dest = tmp_path / "paired"
    compare([(before, after)], dest)
    row = read(dest / "comparison.csv")[0]
    assert row["added_fills"] == row["removed_fills"] == "1"
    assert row["return_pct_delta"] == "1.0" and row["fills_delta"] == "0.0"
    with pytest.raises(ValueError, match="one control"):
        compare([(before, after)], tmp_path / "missing", [])
    compare([(before, after)], tmp_path / "control", [before])
    controlled = read(tmp_path / "control" / "comparison.csv")[0]
    assert controlled["rules_delta_pp"] == "0.0"
    assert controlled["repair_and_mark_delta_pp"] == "1.0"
    assert [x["change"] for x in read(dest / "fills.csv")] == ["removed", "added"]
    write_json(after / "config.json", dict(cfg, interval="1h"))
    with pytest.raises(ValueError, match="settings differ"):
        pair_rows(before, after)
    write_json(after / "config.json", cfg)
    write_csv(
        after / "comparison.csv", [dict(market="US", combination="wrong", return_pct=0)]
    )
    with pytest.raises(ValueError, match="combinations"):
        pair_rows(before, after)
