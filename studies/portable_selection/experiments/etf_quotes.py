"""Private price tape. Keep both unadjusted providers and the source timestamps."""

import sys
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from .common import guard, write, dump, seal, load
from .paper_public import fetch
from .paper_feed import PINS, LAUNCH


def run(root, storage):
    guard(root)
    assert seal(storage / "063") == PINS["063"]
    first = load(storage / "063/sessions.json")[0]
    raw = root / "tape"
    raw.mkdir()
    dump(
        root / "request.json",
        dict(
            symbol="510500.SSE",
            first=first,
            last=LAUNCH,
            fetched=str(datetime.now(timezone.utc)),
            adjusted=False,
        ),
    )
    urls = {
        "sina.json": "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh510500&scale=240&ma=no&datalen=3000",
        "em.json": "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.510500&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61&klt=101&fqt=0&beg=20170101&end=20261221",
        "fund.html": "https://fundf10.eastmoney.com/fhsp_510500.html",
    }
    for year in range(2017, 2027):
        end = f"{year}-12-31" if year < 2026 else LAUNCH
        urls[f"qq{year}.json"] = (
            f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh510500,day,{year}-01-01,{end},320,"
        )
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(fetch, [(raw / k, v) for k, v in urls.items()]))
    write(root / "sources.csv", rows)
    for x in rows:
        path = raw / x["file"]
        print(path.name, path.stat().st_size if path.exists() else x["error"][:55])


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
