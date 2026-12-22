"""Private unadjusted incremental source. Never overwrite a release or prior inputs."""

from pathlib import Path
import sys
import socket
from datetime import date, datetime
from zoneinfo import ZoneInfo
from .common import guard, write, dump, ROOT, PIT_SHA, read
from studies.manage import digest

FIELDS = "date,code,open,high,low,close,preclose,volume,amount,adjustflag,turn,tradestatus,pctChg,isST"
ANCHOR = "2026-12-16"


def collect(rs):
    if rs.error_code != "0":
        raise RuntimeError(rs.error_msg)
    rows = []
    while rs.next():
        rows.append(dict(zip(rs.fields, rs.get_row_data(), strict=True)))
    if rs.error_code != "0" or not rows:
        raise RuntimeError(rs.error_msg or "Empty response")
    return rows


def run(root, storage, data, until):
    import baostock as bs

    guard(root)
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    assert ANCHOR < until <= now.date().isoformat() and (
        until < now.date().isoformat() or now.hour >= 16
    )
    assert (
        storage.resolve() == ROOT.resolve()
        and digest(data / "manifest.json") == PIT_SHA
    )
    assert date.fromisoformat(until).isoformat() == until
    dump(
        root / "request.json",
        dict(source="BaoStock", at=str(now), asof=until, adjustflag="3"),
    )
    socket.setdefaulttimeout(10)
    if bs.login().error_code != "0":
        raise ConnectionError("BaoStock unavailable")
    try:
        days = collect(bs.query_trade_dates(start_date=ANCHOR, end_date=until))
        write(root / "calendar.csv", days)
        sessions = [x["calendar_date"] for x in days if x["is_trading_day"] == "1"]
        assert sessions[0] == ANCHOR and sessions[-1] == until
        members = set()
        for d in sessions:
            u = collect(bs.query_hs300_stocks(date=d))
            write(root / (d + ".csv"), u)
            assert len({x["code"] for x in u}) == len(u) == 300 and all(
                x["updateDate"] <= d for x in u
            )
            members.update(x["code"] for x in u)
        expected = {
            ("sh." if x["symbol"].endswith(".SSE") else "sz.") + x["ticker"]
            for x in read(data / "CN_membership.csv")
            if x["effective"] == "2026-12-14"
        }
        if not expected.issubset(members):
            raise ValueError("Check PIT members")
        print("members", len(members))
        tail = root / "tail"
        tail.mkdir()
        for i, s in enumerate(["sh.000300", *sorted(members)]):
            fields = (
                FIELDS if i else "date,code,open,high,low,close,preclose,volume,amount"
            )
            u = collect(
                bs.query_history_k_data_plus(
                    s,
                    fields,
                    start_date=ANCHOR,
                    end_date=until,
                    frequency="d",
                    adjustflag="3",
                )
            )
            write(tail / (s + ".csv"), u)
            assert [r["date"] for r in u] == sessions and all(
                r["code"] == s for r in u
            ), s
            if i % 25 == 0:
                print("loaded", i)
        dump(root / "sessions.json", sessions)
    finally:
        bs.logout()


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:4]), sys.argv[4])
