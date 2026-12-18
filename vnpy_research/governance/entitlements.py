"""Freeze public, ex-dated A-share corporate actions separately from market prices."""

from datetime import date
import json
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..reporting import write_json

ENDPOINT = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORTS = {"bonus": "RPT_SHAREBONUS_DET", "rights": "RPT_IPO_ALLOTMENT"}


def download(root: Path, end: date, symbols: list[str]) -> None:
    import akshare as ak

    root.mkdir(parents=True, exist_ok=True)
    meta = dict(endpoint=ENDPOINT, reports=REPORTS, start="2010-01-01", end=str(end))
    info = root / "sources.json"
    if info.exists() and json.loads(info.read_text("utf8")) != meta:
        raise ValueError("Use a separate references directory per snapshot")
    write_json(info, meta)
    with requests.Session() as session:
        session.mount(
            "https://",
            HTTPAdapter(
                max_retries=Retry(
                    total=3,
                    backoff_factor=1,
                    status_forcelist=(429, 500, 502, 503, 504),
                )
            ),
        )
        for kind, report in REPORTS.items():
            number, pages = 1, 1
            while number <= pages:
                path = root / f"{kind}_{number:03}.json"
                if not path.exists():
                    response = session.get(
                        ENDPOINT,
                        params={
                            "reportName": report,
                            "columns": "ALL",
                            "pageNumber": str(number),
                            "pageSize": "500",
                            "sortTypes": "-1,1",
                            "sortColumns": "EX_DIVIDEND_DATE,SECUCODE",
                            "filter": f"(EX_DIVIDEND_DATE>='2010-01-01')(EX_DIVIDEND_DATE<='{end}')",
                        },
                        timeout=25,
                    )
                    response.raise_for_status()
                    result = response.json()["result"]
                    if not result or not result["data"]:
                        raise ValueError(f"Empty page: {path}")
                    write_json(path, result)
                pages = json.loads(path.read_text("utf8"))["pages"]
                number += 1
    for symbol in symbols:
        sina = root / f"{symbol}.hfq.json"
        if not sina.exists():
            code, venue = symbol.split(".")
            ticker = {"SSE": "sh", "SZSE": "sz"}[venue] + code
            url = f"https://finance.sina.com.cn/realstock/company/{ticker}/hfq.js"
            response = requests.get(url, timeout=20)
            response.raise_for_status()
            data, _ = json.JSONDecoder().raw_decode(
                response.text.split("=", 1)[1].strip()
            )
            write_json(sina, dict(url=url, data=data["data"]))
        path = root / f"{symbol}.cninfo.json"
        if not path.exists():
            frame = ak.stock_dividend_cninfo(symbol.split(".")[0])
            if frame.empty:
                raise ValueError(f"Missing CNINFO: {symbol}")
            path.write_text(
                frame.to_json(orient="records", date_format="iso", force_ascii=False),
                encoding="utf8",
            )


def pages(root: Path, kind: str) -> list[dict]:
    rows: list[dict] = []
    first = json.loads((root / f"{kind}_001.json").read_text("utf8"))
    for n in range(1, first["pages"] + 1):
        page = json.loads((root / f"{kind}_{n:03}.json").read_text("utf8"))
        if (page["pages"], page["count"]) != (first["pages"], first["count"]):
            raise ValueError(f"Changed report during download: {kind} {n}")
        rows.extend(page["data"])
    if len(rows) != first["count"]:
        raise ValueError(f"Incomplete report: {kind}")
    return rows


def parse(value: str) -> date:
    return date.fromisoformat(value[:10])


# Exceptions require documentary evidence, not inference from the factor.
ANNOUNCEMENTS = {
    ("601318.SSE", "2018-06-07"): (
        1.20,
        "https://static.cninfo.com.cn/finalpage/2018-05-31/1205017466.PDF",
    ),
    ("600900.SSE", "2016-07-19"): (
        0.40,
        "https://static.cninfo.com.cn/finalpage/2016-07-13/1202468389.PDF",
    ),
    ("601088.SSE", "2017-07-10"): (
        2.97,
        "https://static.cninfo.com.cn/finalpage/2017-07-03/1203675941.PDF",
    ),
    ("600519.SSE", "2022-12-27"): (
        21.91,
        "https://static.cninfo.com.cn/finalpage/2022-12-21/1215407396.PDF",
    ),
    ("600519.SSE", "2023-12-20"): (
        19.106,
        "https://static.cninfo.com.cn/finalpage/2023-12-14/1218606528.PDF",
    ),
    ("601857.SSE", "2019-09-24"): (
        0.07765,
        "https://static.cninfo.com.cn/finalpage/2020-08-28/1208277480.PDF#page=158",
    ),
}
LISTINGS = {
    ("600000.SSE", "2016-06-23"): "2016-06-24",
    ("600000.SSE", "2017-05-25"): "2017-05-26",
}


def distributions(
    root: Path, symbol: str, begin: date, end: date, reports: dict[str, list[dict]]
) -> dict[date, dict]:
    result: dict[date, dict] = {}
    code, venue = symbol.split(".")
    ticker = code + {"SSE": ".SH", "SZSE": ".SZ"}[venue]
    # CNINFO separates ordinary and special cash dividends on the same day.
    for row in json.loads((root / f"{symbol}.cninfo.json").read_text("utf8")):
        if not row["除权日"] or not begin <= (day := parse(row["除权日"])) <= end:
            continue
        record = parse(row["股权登记日"])
        if parse(row["实施方案公告日期"]) > record:
            raise ValueError(f"Late announcement: {symbol} {day}")
        entry = result.setdefault(
            day, dict(record=record, cash=0.0, bonus=0.0, transfer=0.0)
        )
        if entry["record"] != record:
            raise ValueError(f"Conflicting record dates: {symbol} {day}")
        if row["派息比例"]:
            pay = parse(row["派息日"])
            if entry.setdefault("payment", pay) != pay:
                raise ValueError(f"Conflicting payment dates: {symbol} {day}")
        if row["送股比例"] or row["转增比例"]:
            listing = LISTINGS.get((symbol, str(day))) or row["股份到账日"]
            if not listing:
                raise ValueError(f"Missing listing: {symbol} {day}")
            entry["listing"] = parse(listing)
        for key, col in zip(
            ("cash", "bonus", "transfer"),
            ("派息比例", "送股比例", "转增比例"),
            strict=True,
        ):
            entry[key] = round(entry[key] + (row[col] or 0) / 10, 10)

    other: dict[date, dict] = {}
    for row in reports["bonus"]:
        if (
            row["SECUCODE"] != ticker
            or not begin <= (day := parse(row["EX_DIVIDEND_DATE"])) <= end
        ):
            continue
        if day in other or row["ASSIGN_PROGRESS"] != "实施分配":
            raise ValueError(f"Check Eastmoney distribution: {symbol} {day}")
        other[day] = row
    for day in result.keys() | other.keys():
        action = result.get(day)
        if not action:
            raise ValueError(f"Missing CNINFO distribution: {symbol} {day}")
        ref = other.get(day, {})
        verified = ANNOUNCEMENTS.get((symbol, str(day)))
        if ref and (
            parse(ref["EQUITY_RECORD_DATE"]) != action["record"]
            or round((ref["BONUS_RATIO"] or 0) / 10, 10) != action["bonus"]
            or round((ref["IT_RATIO"] or 0) / 10, 10) != action["transfer"]
        ):
            raise ValueError(f"Distribution mismatch: {symbol} {day}")
        if not ref or round((ref["PRETAX_BONUS_RMB"] or 0) / 10, 10) != action["cash"]:
            if not verified or action["cash"] != verified[0]:
                raise ValueError(f"Unverified cash distribution: {symbol} {day}")

    for row in reports["rights"]:
        if (
            row["SECUCODE"] != ticker
            or not begin <= (day := parse(row["EX_DIVIDEND_DATE"])) <= end
        ):
            continue
        if (
            day in result
            or not parse(row["FIRST_NOTICE_DATE"])
            <= parse(row["EQUITY_RECORD_DATE"])
            < parse(row["PAY_START_DATE"])
            <= parse(row["PAY_END_DATE"])
            <= day
        ):
            raise ValueError(f"Check rights issue: {symbol} {day}")
        result[day] = dict(
            record=parse(row["EQUITY_RECORD_DATE"]),
            subscribe=parse(row["PAY_START_DATE"]),
            listing=parse(row["LISTING_DATE"]),
            rights=round(row["PLACING_RATIO"] / 10, 10),
            price=row["ISSUE_PRICE"],
        )
    return result


def sina_ratios(root: Path, symbol: str, begin: date, end: date) -> dict[date, float]:
    values = json.loads((root / f"{symbol}.hfq.json").read_text("utf8"))["data"]
    series = sorted((parse(r["d"]), float(r["f"])) for r in values)
    return {
        day: old / new
        for (_, old), (day, new) in zip(series, series[1:], strict=False)
        if begin <= day <= end and old != new
    }
