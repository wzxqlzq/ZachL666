"""Offline checks for the US source archive; no production data or network."""

from hashlib import sha256

import duckdb
import pytest

from vnpy_research.governance import us_raw as raw


def test_saved_file_not_replaced_or_redownloaded(tmp_path, monkeypatch):
    path = tmp_path / "ticker.parquet"
    payload = b"PAR1-example-PAR1"
    raw.publish(path, payload)
    monkeypatch.setattr(raw, "session", lambda: pytest.fail("unexpected network"))
    raw.download("unused", path, sha256(payload).hexdigest())
    with pytest.raises(RuntimeError):
        raw.download("unused", path, "wrong")
    with pytest.raises(FileExistsError):
        raw.publish(path, b"changed")
    assert path.read_bytes() == payload
    raw.publish(tmp_path / "manifest.json", b"{}")
    with pytest.raises(FileExistsError):
        raw.fetch(tmp_path)


def test_profile_counts_bad_keys_bars_and_duplicates():
    sql = """select * from (values
       ('AAA',date '2020-01-01',10,11,9,10,10),
       ('AAA',date '2020-01-01',10,11,9,12,20),
       ('AAA',date '2020-01-02',10,11,9,10,0),
       ('BBB',date '2020-01-03',10,11,9,10,null),
       ('BBB',null,10,11,9,10,10)
       ) t(Ticker,d,o,h,l,c,v)"""
    with duckdb.connect() as db:
        rows = raw.profile(db, sql)
    assert rows[0]["ticker"] == "AAA"
    assert raw.aggregate(rows) == dict(
        symbols=2,
        bars=5,
        duplicates=1,
        first_day="2020-01-01",
        last_day="2020-01-03",
        invalid_keys=1,
        invalid_ohlc=1,
        invalid_volume=1,
        zero_volume=1,
    )


def test_listing_excludes_test_issues_not_etfs(tmp_path):
    directory = tmp_path / "nasdaqtraded.txt"
    raw.publish(
        directory,
        b"Nasdaq Traded|Symbol|ETF|Test Issue\nY|ABC|Y|N\nY|XYZ|N|Y\nFile Creation Time: now\n",
    )
    assert list(raw.listing(tmp_path)) == ["ABC"]


def test_endpoint_comparison_keeps_close_and_adj_close_separate(tmp_path):
    # Same underlying move after a cash distribution. The raw price falls.
    history = tmp_path / "history"
    recent = tmp_path / "yahoo"
    history.mkdir()
    recent.mkdir()
    with duckdb.connect() as db:
        db.execute(f"""copy (select * from (values
            ('A','2025-01-02',10,10,10,10,1),
            ('A','2025-12-31',10,10,10,10,1))
            t(Ticker, Date, Open, High, Low, Close, Volume)) to '{history}/train.parquet' (format parquet)""")
        db.execute(f"""copy (select * from (values
            ('2025-01-02',10,10,10,10,9,1),
            ('2025-12-31',9,9,9,9,9,1))
            t(date,open,high,low,close,adj_close,volume)) to '{recent}/A.parquet' (format parquet)""")
        result = raw.compare_year(db, tmp_path)
    assert result == {
        "tickers": 1,
        "close_within_0_5pp": 0,
        "adj_close_within_0_5pp": 1,
    }
