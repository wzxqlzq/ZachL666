"""Calendar, provider, data-quality and deterministic offline integration tests."""

import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from vnpy_research.cli import execute
from vnpy_research.config import load_config, parse_config
from vnpy_research.data import as_bar, audit, update
from vnpy_research.data.providers import Quote, SinaHistory, YahooHistory, yahoo_ticker
from vnpy_research.data.store import HistoryStore
from vnpy_research.data.types import Request
from vnpy_research.markets import MARKETS

DAY = date(2026, 6, 17)
CN = MARKETS["CN"]
HK = MARKETS["HK"]
US = MARKETS["US"]


def test_calendar_lunch_dst_and_short_sessions() -> None:
    cn = CN.sessions(DAY, DAY + timedelta(days=1))[DAY]
    assert [s.start.hour for s in cn] == [9, 10, 13, 14]
    hk = HK.sessions(DAY, DAY + timedelta(days=1))[DAY]
    assert [(s.start.strftime("%H:%M"), s.end.strftime("%H:%M")) for s in hk[2:4]] == [
        ("11:30", "12:00"),
        ("13:00", "13:30"),
    ]
    assert hk[3].source_start.hour == 12
    us = US.sessions(date(2026, 6, 1), date(2026, 11, 30))
    assert date(2026, 11, 26) not in us
    short = us[date(2026, 11, 27)]
    assert len(short) == 4 and short[-1].end.hour == 13
    assert us[DAY][0].start.utcoffset() == timedelta(hours=-4)
    assert short[0].start.utcoffset() == timedelta(hours=-5)


def test_sources_use_local_starts_and_ignore_extra_snapshots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert yahoo_ticker("00700.SEHK") == "0700.HK"
    assert yahoo_ticker("600519.SSE") == "600519.SS"
    assert yahoo_ticker("000333.SZSE") == "000333.SZ"
    s = HK.sessions(DAY, DAY + timedelta(days=1))[DAY][3]
    req = Request("00700.SEHK", HK, "1h", DAY, DAY, {s.source_start: s.start})
    point = int(s.source_start.timestamp())
    mock = Mock(
        return_value={
            "chart": {
                "result": [
                    {
                        "meta": {"currency": "HKD"},
                        "timestamp": [point, point + 3600],
                        "indicators": {
                            "quote": [
                                {
                                    name: [1, 2]
                                    for name in [
                                        "open",
                                        "high",
                                        "low",
                                        "close",
                                        "volume",
                                    ]
                                }
                            ]
                        },
                        "events": {
                            "dividends": {"a": {"date": point, "amount": 0.55}},
                            "splits": {"b": {"date": point}},
                        },
                    }
                ]
            }
        }
    )
    monkeypatch.setattr("vnpy_research.data.providers.get_json", mock)
    bars = YahooHistory().fetch(req)
    assert len(bars) == 1 and bars[0].stamp == s.start
    daily = YahooHistory().fetch(Request("00700.SEHK", HK, "1d", DAY, DAY, {}))
    assert daily[0].dividend == 0.55 and daily[0].split
    slot = CN.sessions(DAY, DAY + timedelta(days=1))[DAY][2]
    mock.return_value = [
        dict(
            day="2026-06-17 14:00:00",
            open="10",
            high="11",
            low="9",
            close="10",
            volume="130",
        )
    ]
    req = Request("600000.SSE", CN, "1h", DAY, DAY, {slot.end: slot.start})
    assert SinaHistory().fetch(req) == [Quote(slot.start, 10, 11, 9, 10, 130)]


def test_parquet_update_retry_precision_and_duplicates(tmp_path: Path) -> None:
    req = Request("600000.SSE", CN, "1d", date(2025, 12, 31), DAY, {})
    start = datetime(2025, 12, 31, tzinfo=CN.tz)
    bars = [
        Quote(
            start + timedelta(days=i),
            10,
            11,
            9,
            10,
            1,
            dividend=0.0 if i < 110 else 0.51,
        )
        for i in range(120)
    ]
    store = HistoryStore(tmp_path)
    source = Mock()
    source.fetch.side_effect = [[*bars[:-1], bars[0]], bars[-1:]]
    expected = {b.stamp for b in bars}
    _, notes = update(store, req, expected, source)
    assert notes[0].startswith("duplicate")
    assert source.fetch.call_args.args[0].first == bars[-1].stamp.date()
    assert len(list(tmp_path.rglob("*.parquet"))) == 2
    cached, _ = update(store, req, expected, source)
    assert source.fetch.call_count == 2 and cached[bars[-1].stamp].dividend == 0.51
    source.fetch.side_effect = [[bars[0], Quote(start, 10, 11, 9, 11, 1)]]
    with pytest.raises(ValueError, match="Conflicting"):
        update(store, req, expected, source, refresh=True)


def test_quality_thresholds() -> None:
    req = Request("AAPL.NASDAQ", US, "1h", DAY, DAY, {})
    dates = [datetime(2026, 1, 1, tzinfo=US.tz) + timedelta(days=i) for i in range(100)]
    quotes = {t: Quote(t, 10, 11, 9, 10, 1) for t in dates}
    assert audit(req, set(dates), quotes, [], DAY, 0)["status"] == "OK"
    for t in dates[0:10:2]:
        del quotes[t]
    assert audit(req, set(dates), quotes, [], DAY, 0)["status"] == "WARN"
    del quotes[dates[10]]
    assert audit(req, set(dates), quotes, [], DAY, 0)["status"] == "BLOCKED"
    full = {t: Quote(t, 10, 11, 9, 10, 1) for t in dates[4:]}
    assert audit(req, set(dates), full, [], DAY, 0)["status"] == "BLOCKED"
    full = {t: Quote(t, 10, 11, 9, 10, 1, split=True) for t in dates}
    assert audit(req, set(dates), full, [], DAY, 0)["status"] == "BLOCKED"
    assert not Quote(dates[0], 12, 11, 9, 10, 1).valid()


def test_zero_volume_and_cross_provider_precision() -> None:
    stamp = datetime(2026, 6, 17, 9, 30, tzinfo=CN.tz)
    req = Request("600036.SSE", CN, "1h", DAY, DAY, {})
    quote = Quote(stamp, 39.979999, 39.979999, 39.5, 39.979999, 0)
    assert as_bar(req, quote).high_price == 39.98
    row = audit(req, {stamp}, {stamp: quote}, [], DAY, 0)
    assert row["valid"] == 0 and row["status"] == "BLOCKED"


def test_settings_and_bad_lots() -> None:
    path = Path(__file__).parents[1] / "examples" / "turtle_global.json"
    raw = json.loads(path.read_text())
    cfg = parse_config(raw, date(2026, 12, 17))
    assert (cfg.start, cfg.end) == (DAY, date(2026, 12, 16))
    assert cfg.markets[1].lots["00941.SEHK"] == 500
    raw["markets"]["HK"].pop("lot_sizes")
    with pytest.raises(ValueError, match="lot_sizes"):
        parse_config(raw)


def test_three_market_csv_offline_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "vnpy_research.data.providers.get_json",
        Mock(side_effect=AssertionError("offline")),
    )
    markets = {}
    for symbol, rules in [("600000.SSE", CN), ("00700.SEHK", HK), ("AAPL.NASDAQ", US)]:
        markets[rules.code] = dict(
            initial_cash=100000,
            currency=rules.currency,
            symbols=[symbol],
            lot_sizes={symbol: 1},
        )
        sessions = rules.sessions(DAY - timedelta(days=270), DAY)
        for interval in ("1d", "1h"):
            with (tmp_path / f"{symbol}.{interval}.csv").open(
                "w", newline=""
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow(["datetime", "open", "high", "low", "close", "volume"])
                if interval == "1d":
                    for d in sessions:
                        writer.writerow([str(d), 9.5, 10, 9, 9.5, 100])
                else:
                    for s in sessions[DAY]:
                        writer.writerow([s.start.isoformat(), 11, 12, 10, 11, 100])
    config = parse_config(
        dict(name="test", interval="1h", markets=markets, start=str(DAY), end=str(DAY)),
        DAY + timedelta(days=1),
    )
    data = tmp_path / "data"
    out = tmp_path / "out"
    first, ok = execute(config, "run", data, out, tmp_path)
    assert ok
    second, ok = execute(load_config(first / "config.json"), "backtest", data, out)
    assert ok
    for file in first.rglob("*.csv"):
        assert file.read_bytes() == (second / file.relative_to(first)).read_bytes()
    for code in markets:
        with (second / code / "trades.csv").open(encoding="utf-8-sig") as reader:
            assert next(csv.DictReader(reader))["status"] == "OPEN"
    report = (second / "report.html").read_text(encoding="utf-8")
    assert "<script src=" not in report and "海龟策略" in report
    assert (second / "comparison.csv").is_file()
    empty, ok = execute(config, "backtest", tmp_path / "empty", out)
    assert not ok and not (empty / "comparison.csv").exists()
    assert "BLOCKED" in (empty / "data_quality.csv").read_text(encoding="utf-8")
