"""Synthetic data integrity and matched cost checks, with no trading data fetch."""

from hashlib import sha256

import pytest

from studies.cn_cross.ashare.panel import reconcile, reprice, run, summary

PIN = sha256(b"synthetic").hexdigest()
ORDER = dict(
    strategy="test",
    symbol="600000.SSE",
    day="2024-03-01",
    side="BUY",
    qty="1000",
    source_ids="1",
    open="10",
    high="10.1",
    low="9.9",
    close="10",
    upper="11",
    lower="9",
    volume="480000",
)


def data():
    bars = []
    for i in range(48):
        h, m = divmod((570 if i < 24 else 780) + 5 * (1 + i % 24), 60)
        bars.append(
            dict(
                time=f"20240301{h:02d}{m:02d}00000",
                open="10.1" if i == 1 else "10",
                high="10.1",
                low="9.9",
                close="10",
                volume="10000",
            )
        )
    return bars


def test_minute_check_and_missing_data():
    bars = data()
    audit, session = reconcile(ORDER, bars, PIN)
    assert audit["status"] == "ok" and audit["volume_delta"] == 0
    assert session.first_includes_auction and len(session.bars) == 24
    assert reconcile(ORDER, [], PIN)[0]["status"] == "missing"
    assert reconcile(ORDER, bars[:-1], PIN)[0]["status"] == "count"
    assert reconcile(ORDER | dict(high="10.11"), bars, PIN)[0]["status"] == "ohlc"
    assert reconcile(ORDER | dict(volume="478000"), bars, PIN)[0]["status"] == "ok"
    assert reconcile(ORDER | dict(volume="470000"), bars, PIN)[0]["status"] == "volume"
    bars[0], bars[1] = bars[1], bars[0]
    assert reconcile(ORDER, bars, PIN)[0]["status"] == "clock"


def test_pairing_uses_matched_nominal_and_correct_cost_sign():
    _, s = reconcile(ORDER, data(), PIN)
    records = [
        reprice(ORDER, s, "ok", 5, 1, 0.05),
        reprice(ORDER | dict(side="SELL", qty="200"), s, "ok", 5, 1, 0.05),
        reprice(ORDER, None, "missing", 5, 1, 0.05),
    ]
    stats = {x["side"]: x for x in summary(records)}
    assert stats["BUY"]["delay_bps"] == pytest.approx(100)
    assert stats["SELL"]["delay_bps"] == pytest.approx(-100)
    a = stats["ALL"]
    assert (a["orders"], a["paired"], a["full"], a["partial"]) == (3, 2, 1, 1)
    assert a["value_coverage"] == pytest.approx(1200 / 2200)
    assert a["fill_rate"] == pytest.approx(700 / 1200)
    assert a["delay_bps"] == pytest.approx(300 / 7)
    assert a["pure_bps"] == pytest.approx(800 / 12)


def test_zero_bar_not_zero_cost():
    bars = data()
    bars[1]["volume"] = "0"
    audit, s = reconcile(ORDER | dict(volume="470000"), bars, PIN)
    assert audit["zero_bars"] == 1
    detail = reprice(ORDER, s, "ok", 5, 1, 0.1)
    assert detail["submitted"] == 1000 and detail["filled"] == 0
    assert detail["pure_bps"] is None and detail["delay_bps"] is None
    for a in summary([detail]):
        assert a["unfilled"] == 1 and a["fill_rate"] == 0
        assert a["delay_bps"] is None and a["pure_bps"] is None


def test_all_missing_and_invalid_lot():
    _, s = reconcile(ORDER, data(), PIN)
    detail = reprice(ORDER | dict(qty=99), s, "ok", 5, 1, 0.1)
    assert detail["status"] == "illegal_lot"
    for a in summary([detail]):
        assert a["paired"] == 0 and a["filled_value"] == 0
        assert a["delay_bps"] is None and a["fill_rate"] is None


def test_three_bar_reference_weights_and_limit_skip():
    bars = data()
    bars[1].update(open="11", high="11")
    _, s = reconcile(ORDER | dict(high="11"), bars, PIN)
    detail = reprice(ORDER, s, "ok", 5, 3, 0.10)
    assert detail["path"] == "price_limit|filled|filled"
    assert detail["filled"] == 700 and detail["remaining"] == 300
    assert detail["pure_bps"] == pytest.approx(300)
    assert detail["delay_bps"] == pytest.approx(0)


def test_source_digest_before_archive_read(tmp_path):
    source = tmp_path / "synthetic.gz"
    source.write_bytes(b"test")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        run(tmp_path, source, PIN, tmp_path / "no-archive.zip")
