"""Freeze public index constituents as a local CSV; never fetch during replay."""

import argparse
import csv
from datetime import date
from io import BytesIO, StringIO
from pathlib import Path
import re

import requests
from python_calamine import CalamineWorkbook

ARCHIVE = "https://yfiua.github.io/index-constituents"
HKEX = "https://www.hkex.com.hk/eng/services/trading/securities/securitieslists/ListOfSecurities.xlsx"
NASDAQ = "https://www.nasdaqtrader.com/dynamic/SymDir"
CSI = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls"
SP500 = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
HSI = "https://zh.wikipedia.org/wiki/恒生指數"


def get(url: str) -> bytes:
    response = requests.get(
        url,
        headers={
            "User-Agent": "vnpy-research/0.1 (Research data import; https://github.com/vnpy/vnpy)"
        },
        timeout=45,
    )
    response.raise_for_status()
    return response.content


def metadata(index: str) -> dict[str, tuple[str, int]]:
    result: dict[str, tuple[str, int]] = {}
    if index == "hsi":
        sheet = CalamineWorkbook.from_filelike(BytesIO(get(HKEX))).get_sheet_by_index(0)
        for row in sheet.to_python():
            code = str(row[0])
            if code.isdigit() and row[4]:
                result[code.zfill(5)] = (
                    code.zfill(5) + ".SEHK",
                    int(str(row[4]).replace(",", "")),
                )
    if index == "sp500":
        for file, venue in (("nasdaqlisted", "NASDAQ"), ("otherlisted", "NYSE")):
            lines = get(f"{NASDAQ}/{file}.txt").decode("utf-8-sig").splitlines()
            for record in csv.DictReader(lines, delimiter="|"):
                if (
                    record.get("Exchange", "N") not in ("N", "Z")
                    or record.get("Test Issue") != "N"
                ):
                    continue
                ticker = record[
                    "Symbol" if venue == "NASDAQ" else "ACT Symbol"
                ].replace("-", ".")
                exchange = "BATS" if record.get("Exchange") == "Z" else venue
                result[ticker] = (ticker + "." + exchange, 1)
    return result


def effective(month: str) -> str:
    """Use completed monthly snapshots only from the following month."""
    if not month:
        return ""
    stamp = date.fromisoformat(month + "-01")
    if stamp >= date.today().replace(day=1):
        raise ValueError("Only completed archive months are supported")
    return str(date(stamp.year + stamp.month // 12, stamp.month % 12 + 1, 1))


def tickers(index: str, month: str) -> list[str]:
    if month:
        prefix = month.replace("-", "/")
        raw = get(f"{ARCHIVE}/{prefix}/constituents-{index}.csv")
    elif index == "csi300":
        rows = (
            CalamineWorkbook.from_filelike(BytesIO(get(CSI)))
            .get_sheet_by_index(0)
            .to_python()
        )
        venues = {"Shanghai Stock Exchange": "SS", "Shenzhen Stock Exchange": "SZ"}
        return [f"{r[4]}.{venues[str(r[8])]}" for r in rows[1:]]
    elif index == "hsi":
        for part in get(HSI).decode().split("<table")[1:]:
            table = part.split("</table>")[0]
            if "股份代號" in table and "流通系數" in table:
                rows_html = [row for row in table.split("<tr>") if "<td" in row]
                return [re.findall(r"<td>([0-9]{5})\s*<", row)[0] for row in rows_html]
        raise ValueError("HSI constituent table not found")
    else:
        raw = get(SP500)
    return [
        row["Symbol"].strip()
        for row in csv.DictReader(StringIO(raw.decode("utf-8-sig")))
    ]


def constituents(
    index: str, month: str, details: dict[str, tuple[str, int]]
) -> list[tuple[str, int]]:
    result = []
    missing = []
    for symbol in tickers(index, month):
        if index == "csi300":
            if not re.fullmatch(r"[0-9]{6}\.(SS|SZ)", symbol):
                raise ValueError(f"Unknown mainland ticker: {symbol}")
            result.append(
                (symbol[:6] + (".SSE" if symbol.endswith(".SS") else ".SZSE"), 100)
            )
        else:
            key = (
                symbol.removesuffix(".HK").zfill(5)
                if index == "hsi"
                else symbol.replace("-", ".")
            )
            if key not in details:
                missing.append(symbol)
            else:
                result.append(details[key])
    if missing:
        raise ValueError("Missing lot/venue (supply --metadata): " + ", ".join(missing))
    if not result or len(set(result)) != len(result):
        raise ValueError(f"Empty or duplicate {index} snapshot {month}")
    if len(result) < {"csi300": 300, "hsi": 60, "sp500": 490}[index]:
        raise ValueError(f"Unexpectedly short {index} snapshot {month}")
    return sorted(result)


def freeze(
    index: str, months: list[str], output: Path, overrides: Path | None = None
) -> None:
    dates = {month: effective(month) for month in (months or [""])}
    details = metadata(index)
    if overrides:
        with overrides.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                symbol = row["symbol"]
                details[symbol.rsplit(".", 1)[0]] = (symbol, int(row["lot_size"]))
    rows: list[tuple[str, str, int]] = []
    for month, day in sorted(dates.items()):
        members = constituents(index, month, details)
        rows.extend((day, vt, lot) for vt, lot in members)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["effective", "symbol", "lot_size"])
        writer.writerows(rows)
    print(f"{index} · {len(dates)} 期 · {len(rows)} 条 · {output}")


def main(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vnpy-research universe")
    parser.add_argument("--index", choices=("csi300", "hsi", "sp500"), required=True)
    parser.add_argument(
        "--months",
        nargs="+",
        metavar="YYYY-MM",
        help="历史快照，次月生效；省略则生成固定池",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, help="补充或覆盖交易所和手数的 CSV")
    opts = parser.parse_args(args)
    try:
        freeze(opts.index, opts.months, opts.output, opts.metadata)
    except (KeyError, ValueError, OSError, IndexError) as exc:
        parser.error(str(exc))
    return 0
