"""Offline US snapshot guards and paired signal sensitivity, without a network connection."""

from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from vnpy_research.analytics.benchmarks import benchmarks
from vnpy_research.cli import execute
from vnpy_research.config import parse_config
from vnpy_research.data import HistoryStore, Quote, Request, prepare
from vnpy_research.governance.build import hashes
from vnpy_research.governance.us import (
    US,
    classify,
    check_cash,
    publish_symbol,
    sensitivity,
    stamp,
)
from vnpy_research.reporting import write_csv, write_json

D = date(2024, 5, 10)
B = (100, 101, 99, 100, 1000)


def test_price_vs_volume_and_quarantine() -> None:
    assert classify(B, B) == "matched"
    assert classify(B, (*B[:4], 1100)) == "volume_watch"
    assert classify(B, (100, 101, 99, 100.10, 1000)) == "price_watch"
    assert classify(B, (100, 101, 99, 100.30, 1000)) == "quarantined"
    assert classify((100, 104, 99, 100, 1000), B) == "quarantined"
    assert classify(B, (98, *B[1:])) == "yahoo_only"
    assert classify((*B[:4], 0), B) == "nasdaq_only"
    assert classify((None,) * 5, (None,) * 5) == "missing"
    assert check_cash("ABC", D, 100, 1, 0.99) == 0.99
    with pytest.raises(ValueError, match="dividend"):
        check_cash("ABC", D, 100, 0, 0.99)


def test_signal_audit_is_point_in_time_and_resets_after_gaps(tmp_path: Path) -> None:
    def pair(i, y=100, n=100, both=True, bad=False, cash=0):
        return (
            "ABC",
            D + timedelta(days=i),
            100,
            101,
            99,
            y,
            100,
            101,
            99,
            n,
            cash,
            both,
            bad,
        )

    past = [pair(i) for i in range(55)]
    stats = sensitivity(
        past + [pair(55, 101.01, 101), pair(56, both=False)] + past, tmp_path
    )
    assert stats["published"]["windows"] == 1
    assert stats["published"]["breakout_different"] == 1
    assert stats["published"]["breakout_sensitive_5bp"] == 1
    results = sensitivity(past + [pair(55, 100, 100, cash=2, bad=True)], tmp_path)
    assert results["review"]["breakout_either"] == 1 and "published" not in results


def test_calendar_and_unsupported_distribution(tmp_path: Path) -> None:
    days = [D, D + timedelta(days=1)]
    with duckdb.connect() as db:
        db.execute(
            """create table quotes as select 'ABC' id,?::date d,
            100 o,101 h,99 lo,100 c,1000 v,100 no_,101 nh,99 nl,100 nc,1000 nv,
            100 adj,0 cash,0::double ratio""",
            [D],
        )
        args = db, HistoryStore(tmp_path), "ABC", days, [], [], []
        with pytest.raises(ValueError, match="calendar gap"):
            publish_symbol(*args)
        db.execute(
            "insert into quotes select * replace(? as d, 1.067 as ratio) from quotes",
            [days[1]],
        )
        with pytest.raises(ValueError, match="Nonstandard"):
            publish_symbol(*args)


def test_release_cash_once_split_units_and_integrity(tmp_path: Path) -> None:
    s = "ABC.NASDAQ"
    sessions = list(US.sessions(date(2023, 9, 1), D))
    root = tmp_path / "data"
    for symbol in [s, "NDX"]:
        req = Request(symbol, US, "1d", sessions[0], D, {})
        bars = []
        for d in sessions:
            close = 99 if symbol == s and d == D else 100
            bars.append(
                Quote(
                    stamp(d),
                    close,
                    close,
                    close,
                    close,
                    1000,
                    split=2 if symbol == s and d == sessions[-2] else 0,
                )
            )
        HistoryStore(root).merge(req, bars)
    path = root / "us_actions.csv"
    write_csv(
        path,
        [
            dict(
                symbol=s,
                record=sessions[-2],
                ex=D,
                multiplier=0.99,
                cash=1,
                bonus=0,
                transfer=0,
                rights=0,
                price=0,
                payment=D,
                listing="",
                subscribe="",
            )
        ],
    )
    write_json(
        root / "manifest.json",
        dict(
            schema=3,
            as_of=str(D),
            events=hashes(root, "us_actions.csv"),
            partitions=hashes(root, "*/*/*/*.parquet"),
        ),
    )
    cfg = parse_config(
        dict(
            name="check",
            interval="1d",
            start=str(sessions[-3]),
            end=str(D),
            benchmarks=True,
            markets={"US": dict(initial_cash=10000, currency="USD", symbols=[s])},
            execution=dict(commission_bps=0, slippage_bps=0),
        )
    )
    market = cfg.markets[0]
    h = prepare(cfg, market, root, False)
    assert h.index_name == "NDX" and not h.dividends and not h.blocked
    assert benchmarks(market, h)[-1]["equal_weight_nav"] == 1
    assert h.daily[s][sessions[-2]].close_price == 100
    p = h.completed(55)
    h.rebase(p, D)
    assert p[s][-1].close_price == 99
    write_csv(path, [{"corrupt": 1}])
    with pytest.raises(ValueError, match="integrity"):
        execute(cfg, "backtest", root, tmp_path / "runs")
