"""Check availability of a dated marketwide total-cap series, without filling any gaps."""

from pathlib import Path
import sys
from urllib.request import urlopen, Request
from urllib.parse import urlencode
from .common import guard, dump, load


def probe(root):
    guard(root)
    out = {}
    for date in ("2022-05-27", "2016-12-30", "2026-09-18"):
        params = dict(
            reportName="RPT_VALUEANALYSIS_DET",
            columns="TRADE_DATE,TOTAL_MARKET_CAP,TOTAL_SHARES,CLOSE_PRICE,SECUCODE",
            filter="(TRADE_DATE='" + date + "')",
            pageSize=10,
            pageNumber=1,
            source="WEB",
            client="WEB",
        )
        url = "https://datacenter-web.eastmoney.com/api/data/v1/get?" + urlencode(
            params
        )
        item = dict(url=url)
        try:
            with urlopen(
                Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10
            ) as req:
                content = req.read(100000)
            dst = root / (date + ".json")
            with dst.open("xb") as f:
                f.write(content)
            result = load(dst)
            item.update(
                status=result.get("message"),
                count=(result.get("result") or {}).get("count"),
            )
        except (OSError, ValueError) as e:
            item["error"] = repr(e)
        out[date] = item
        print(date, {k: v for k, v in item.items() if k != "url"})
    dump(root / "availability.json", out)


if __name__ == "__main__":
    probe(Path(sys.argv[1]))
