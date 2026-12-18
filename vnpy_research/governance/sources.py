"""Persist independent, unadjusted observations separately from the trading cache."""

from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timezone, timedelta
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import requests

from ..data.providers import yahoo_ticker
from ..markets import MARKETS

CSI = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500"
SINA = "https://finance.sina.com.cn"
TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


def corroborate(market: str, symbol: str, first: date, last: date) -> dict:
    """An additional raw daily series, not another adjusted-price series."""
    code, _, venue = symbol.partition(".")
    if market == "HK":
        ticker = "hk" + code
    elif market == "CN":
        ticker = ("sh" if venue == "SSE" else "sz") + code
    else:
        ticker = "us" + code + {"NASDAQ": ".OQ", "NYSE": ".N"}[venue]
    days = {}
    for year in range(first.year, last.year + 1, 2):
        start = max(first, date(year, 1, 1))
        end = min(last, date(year + 1, 12, 31))
        params = {"param": f"{ticker},day,{start},{end},640,"}
        data = fetch(TENCENT, params).json()["data"][ticker]["day"]
        for day, op, cl, hi, lo, vol, *_ in data:
            if str(first) <= day <= str(last):
                days[day] = [
                    float(op),
                    float(hi),
                    float(lo),
                    float(cl),
                    float(vol) * (100 if market == "CN" else 1),
                ]
    return {
        "url": TENCENT,
        "symbol": symbol,
        "market": market,
        "ticker": ticker,
        "days": days,
    }


def fetch(url: str, params: dict | None = None) -> requests.Response:
    response = requests.get(
        url, params=params, timeout=(10, 50), headers={"User-Agent": "Mozilla/5.0"}
    )
    response.raise_for_status()
    return response


def sina(symbol: str, market: str) -> tuple[str, list[dict]]:
    # Use only the decoder shipped with AkShare, never executable text from a response.
    from akshare.stock.cons import hk_js_decode, zh_js_decode
    from py_mini_racer import MiniRacer

    ticker, _, exchange = symbol.partition(".")
    if market == "CN":
        ticker = ("sh" if exchange == "SSE" else "sz") + ticker
        url = f"{SINA}/realstock/company/{ticker}/hisdata_klc2/klc_kl.js"
    elif market == "HK":
        url = f"{SINA}/stock/hkstock/{ticker}/klc_kl.js"
    else:
        url = f"{SINA}/us_stock/company/hisdata/klc_kl_{ticker}.js"
    match = re.search(r'=\s*"([^"]+)"', fetch(url).text)
    if not match:
        raise ValueError(f"Missing series: {url}")
    with MiniRacer() as js:
        js.eval(zh_js_decode if market == "US" else hk_js_decode)
        rows = js.call("d", match[1])
    return url, rows


def reference(market: str, symbol: str, first: date, last: date) -> dict:
    days: dict[str, list[float]] = {}
    if symbol == "SP500":
        url = FRED + f"&cosd={first}&coed={last}"
        response = requests.get(url, timeout=55)
        response.raise_for_status()
        for row in csv.DictReader(StringIO(response.text)):
            if row["SP500"] not in ("", "."):
                days[row["observation_date"]] = [float(row["SP500"])]
    elif symbol == "CSI300":
        url = CSI
        for y in range(first.year, last.year + 1, 2):
            params = {
                "indexCode": "000300",
                "startDate": max(first, date(y, 1, 1)).strftime("%Y%m%d"),
                "endDate": min(last, date(y + 1, 12, 31)).strftime("%Y%m%d"),
            }
            for item in fetch(url, params).json()["data"]:
                if item["indexCode"] != "000300":
                    raise ValueError("Unexpected CSI code")
                key = str(datetime.strptime(item["tradeDate"], "%Y%m%d").date())
                days[key] = [
                    float(item[k])
                    for k in ("open", "high", "low", "close", "tradingVol")
                ]
    else:
        url, rows = sina(symbol, market)
        for row in rows:
            key = row["date"][:10]
            if not str(first) <= key <= str(last):
                continue
            prices = [float(row[k]) for k in ("open", "high", "low", "close", "volume")]
            if days.setdefault(key, prices) != prices:
                raise ValueError(f"Conflicting reference: {symbol} {key}")
    return {"url": url, "symbol": symbol, "market": market, "days": days}


def hourly(
    market: str, symbol: str, first: date, last: date, interval: str = "1h"
) -> dict:
    tz = MARKETS[market].tz
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_ticker(symbol)}"
    params = {
        "interval": interval,
        "period1": int(
            datetime.fromordinal(first.toordinal()).replace(tzinfo=tz).timestamp()
        ),
        "period2": int(
            datetime.fromordinal(last.toordinal() + 1).replace(tzinfo=tz).timestamp()
        ),
        "events": "div,splits",
        "includePrePost": "false",
    }
    result = fetch(url, params).json()["chart"]["result"][0]
    if result["meta"]["currency"] != MARKETS[market].currency or result["meta"][
        "symbol"
    ] != yahoo_ticker(symbol):
        raise ValueError("Ticker or currency mismatch")
    q = result["indicators"]["quote"][0]
    points = {
        datetime.fromtimestamp(t, tz).isoformat(): [
            q[k][i] for k in ("open", "high", "low", "close", "volume")
        ]
        for i, t in enumerate(result["timestamp"])
    }
    return {"url": url, "symbol": symbol, "market": market, "points": points}


def download(root: Path, dest: Path) -> None:
    """A failed request cannot overwrite a good snapshot. Re-run to resume."""
    import duckdb

    with duckdb.connect(":memory:", config={"threads": "2"}) as db:
        items = db.execute(
            """select split_part(filename,'/',-4),split_part(filename,'/',-3),
                split_part(filename,'/',-2),min(stamp),max(stamp)
                from read_parquet(?,filename=true,union_by_name=true) group by all order by 1,2,3""",
            [[p.as_posix() for p in root.glob("*/*/*/*.parquet")]],
        ).fetchall()
    dest.mkdir(parents=True, exist_ok=True)

    def task(info: tuple[str, str, str, int, int]) -> None:
        market, symbol, interval, lo, hi = info
        if market == "CN" and interval == "1h":
            return
        if interval == "1d" and symbol not in ("CSI300", "SP500"):
            task((market, symbol, "check", lo, hi))
        path = dest / f"{symbol}.{interval}.json"
        if path.exists():
            return
        tz = MARKETS[market].tz
        start, end = (datetime.fromtimestamp(t, tz).date() for t in (lo, hi))
        try:
            if interval in ("30m", "1h"):
                start = max(
                    start,
                    datetime.now(tz).date()
                    - timedelta(days=59 if interval == "30m" else 729),
                )
                if start > end:
                    return
            if interval == "check":
                payload = corroborate(market, symbol, start, end)
            elif interval == "1d":
                payload = reference(market, symbol, start, end)
            else:
                payload = hourly(market, symbol, start, end, interval)
            data = payload["days" if interval in ("1d", "check") else "points"]
            if not data:
                raise ValueError("Empty history")
            payload["retrieved"] = datetime.now(timezone.utc).isoformat()
            with NamedTemporaryFile("w", encoding="utf-8", dir=dest, delete=False) as f:
                json.dump(payload, f, allow_nan=False)
            Path(f.name).replace(path)
            print(symbol, interval, len(data), flush=True)
        except Exception as exc:
            print("Failed", symbol, interval, str(exc)[:160], flush=True)

    items.extend(
        [(m, s, "30m", lo, hi) for m, s, k, lo, hi in items if k == "1h" and m != "CN"]
    )
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(task, items))
