"""Offline integration: daily signals, as-of pools and price/hold controls."""

import csv
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from vnpy_research import universe
from vnpy_research.analytics.benchmarks import benchmarks, relative
from vnpy_research.cli import execute
from vnpy_research.config import (
    FixedSettings,
    MomentumSettings,
    load_config,
    parse_config,
)
from vnpy_research.data import HistoryStore, Quote, Request, audit, prepare, update
from vnpy_research.data.providers import CsvHistory, EastmoneyIndex, TencentIndex
from vnpy_research.engine import replay
from vnpy_research.data.providers import TencentHourly
from vnpy_research.markets import MARKETS
from vnpy_research.selectors import build_schedule

A = "AAPL.NASDAQ"
B = "MSFT.NASDAQ"
START = date(2025, 3, 3)
END = date(2025, 3, 5)
US = MARKETS["US"]


def config(**spec: object) -> dict:
    return dict(
        name="daily",
        interval="1d",
        start=str(START),
        end=str(END),
        benchmarks=True,
        markets={"US": dict(initial_cash=10000, currency="USD", **spec)},
        execution=dict(slippage_bps=0, commission_bps=0),
    )


def daily_data(tmp_path: Path) -> None:
    sessions = US.sessions(START - timedelta(days=270), END)
    for vt in (A, B, "SP500"):
        with (tmp_path / f"{vt}.1d.csv").open("w", newline="") as stream:
            out = csv.writer(stream)
            out.writerow("datetime open high low close volume dividend split".split())
            for d in sessions:
                if vt == "SP500":
                    out.writerow([d, 100, 112, 99, 110, 0, 0, 0])
                elif d < START:
                    out.writerow([d, 10, 11, 9, 10, 100, 0, 0])
                elif d == START:
                    out.writerow([d, 10, 25, 9, 12, 100, 1, 0])
                elif d == END:
                    out.writerow([d, 13, 16, 12, 15, 100, 0.5, 0])
                else:
                    out.writerow([d, 12, 12, 12, 12, 0, 0, 0])


def test_daily_breakout_and_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    daily_data(tmp_path)
    monkeypatch.setattr("requests.get", Mock(side_effect=AssertionError("offline")))
    cfg = parse_config(config(symbols=[A]))
    market = cfg.markets[0]
    cache = tmp_path / "db"
    history = prepare(cfg, market, cache, True, tmp_path)
    assert all(len(v) == 1 for v in history.sessions.values())
    result = replay(market, cfg.strategy, history)
    assert result.signals[0].time == history.sessions[START][0].end
    assert result.signals[0].channel == 11  # today's high is 25
    order = result.orders[0]
    assert order.time == history.sessions[END][0].start and order.fill_price == 13
    base = benchmarks(market, history)
    assert base[0]["equal_weight_nav"] == base[1]["equal_weight_nav"] == 1.2
    assert base[-1]["equal_weight_nav"] == 1.55  # no entitlement on entry
    assert base[-1]["index_nav"] == 1.1
    assert relative({"return_pct": 20}, base)[
        "excess_equal_weight_pct"
    ] == pytest.approx(-35)
    assert not list(cache.rglob("1h"))
    path, ok = execute(cfg, "backtest", cache, tmp_path / "out")
    assert ok and (path / "US/benchmarks.csv").exists()
    assert "日线确认" in (path / "report.html").read_text()
    raw = cfg.raw.copy()
    del raw["strategy"]
    raw.update(
        selectors={"all": {"name": "fixed"}}, strategies={"test": {"name": "turtle"}}
    )
    batch, ok = execute(parse_config(raw), "backtest", cache, tmp_path / "out")
    assert ok and "excess_index_pct" in (batch / "comparison.csv").read_text()
    assert (batch / "US/benchmarks.csv").read_bytes() == (
        path / "US/benchmarks.csv"
    ).read_bytes()


def test_snapshot_filters_before_ranking_and_cancels(tmp_path: Path) -> None:
    daily_data(tmp_path)
    pool = tmp_path / "members.csv"
    pool.write_text(
        f"effective,symbol,lot_size\n2025-03-01,{B},1\n2025-03-04,{A},1\n2025-04-01,BAD,1\n"
    )
    raw = config(universe_csv=pool.name)
    file = tmp_path / "cfg.json"
    file.write_text(json.dumps(raw))
    cfg = load_config(file)
    market = cfg.markets[0]
    history = prepare(cfg, market, tmp_path / "db", True, tmp_path)
    assert not history.blocked
    assert market.eligible(START) == (B,) and market.eligible(END) == (A,)
    assert parse_config(cfg.raw) == cfg  # independent of original CSV
    weekly = build_schedule(FixedSettings(frequency="weekly"), history, market=market)
    assert weekly[START].symbols == (B,)
    assert weekly[START + timedelta(days=1)].symbols == ()
    ranked = build_schedule(MomentumSettings(top_n=1), history, market=market)
    assert ranked[START].symbols == (B,)
    assert ranked[START + timedelta(days=1)].symbols == (A,)
    result = replay(market, cfg.strategy, history)
    assert result.orders[0].reason == "left_pool"
    pool.write_text(f"effective,symbol,lot_size\n2025-04-01,{A},1\n")
    with pytest.raises(ValueError, match="No membership"):
        load_config(file)
    pool.write_text(f"effective,symbol,lot_size\n,{B},10\n")
    assert load_config(file).markets[0].lots == {B: 10}


def test_split_adjustment_and_fallback(tmp_path: Path) -> None:
    req = Request(A, US, "1d", START, END, {})
    (tmp_path / f"{A}.1d.csv").write_text(
        "datetime,open,high,low,close,volume,dividend,split\n"
        "2025-03-03,20,22,18,20,10,2,0\n2025-03-04,10,11,9,10,20,0,2\n"
    )
    pre, post = CsvHistory(tmp_path).fetch(req)
    assert (pre.close, pre.volume, pre.dividend) == (10, 20, 1)
    assert post.split == 2 and post.open == pre.open
    store = HistoryStore(tmp_path / "db")
    primary = Mock()
    backup = Mock()
    primary.fetch.return_value = [pre]
    backup.fetch.return_value = [post]
    stamps = {pre.stamp, post.stamp}
    with pytest.raises(ValueError, match="new split"):
        update(store, req, stamps, primary, fallback=backup)
    primary.fetch.side_effect = OSError("offline")
    backup.fetch.return_value = [pre, post]
    quotes, notes = update(store, req, stamps, primary, refresh=True, fallback=backup)
    assert notes[-1].startswith("fallback") and quotes[post.stamp].split == 2
    assert audit(req, stamps, quotes, [], START, 0)["status"] == "OK"


def test_index_feeds(monkeypatch: pytest.MonkeyPatch) -> None:
    cn = MARKETS["CN"]
    req = Request("CSI300", cn, "1d", START, END, {})
    tencent = {
        "data": {"sh000300": {"day": [[str(START), "10", "11", "12", "9", "50"]]}}
    }
    east = {"data": {"code": "000300", "klines": [f"{START},10,11,12,9,50,25"]}}
    monkeypatch.setattr(
        "vnpy_research.data.providers.get_json", Mock(side_effect=[tencent, east])
    )
    stamp = datetime(2025, 3, 3, tzinfo=cn.tz)
    assert (
        TencentIndex().fetch(req)
        == EastmoneyIndex().fetch(req)
        == [Quote(stamp, 10, 12, 9, 11, 50)]
    )
    assert audit(req, {stamp}, {}, [], START, 0)["status"] == "BLOCKED"
    slot = cn.sessions(START, END)[START][0]
    req = Request("600519.SSE", cn, "1h", START, END, {slot.end: slot.start})
    mock = Mock(
        return_value={
            "data": {
                "sh600519": {"m60": [["202503031030", "10", "11", "12", "9", "5.21"]]}
            }
        }
    )
    monkeypatch.setattr("vnpy_research.data.providers.get_json", mock)
    assert TencentHourly().fetch(req) == [Quote(slot.start, 10, 12, 9, 11, 521)]


def test_freeze_months(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    members = "Symbol,Name\n" + "".join(f"{i:06d}.SS,example\n" for i in range(300))
    mock = Mock(return_value=members.encode())
    monkeypatch.setattr(universe, "get", mock)
    path = tmp_path / "fixed.csv"
    universe.freeze("csi300", ["2024-12"], path)
    assert "/2024/12/" in mock.call_args.args[0]
    assert path.read_text().splitlines()[1] == "2025-01-01,000000.SSE,100"
    with pytest.raises(FileExistsError):
        universe.freeze("csi300", ["2024-12"], path)
    mock.return_value = b"Symbol,Name\n0011.HK,test\n"
    with pytest.raises(ValueError, match="0011.HK"):
        universe.constituents("hsi", "2024-01", {})


def test_suspension_conflict(tmp_path: Path) -> None:
    daily_data(tmp_path)
    cfg = parse_config(config(symbols=[A], suspensions={A: [[str(START), str(START)]]}))
    with pytest.raises(ValueError, match="positive volume"):
        prepare(cfg, cfg.markets[0], tmp_path / "db", True, tmp_path)
