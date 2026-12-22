"""Archive the exact dated market-cap reports. No imputation or status substitution."""

import sys
import gzip
import json
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.parse import urlencode
from concurrent.futures import ThreadPoolExecutor
from .common import guard, read, write, seal
from .cn_actions import PIN8

BASE = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def get(root, d, large=False):
    query = (
        "(TRADE_DATE='" + d + "')" + ("(TOTAL_MARKET_CAP>20000000000)" if large else "")
    )
    params = dict(
        reportName="RPT_VALUEANALYSIS_DET",
        columns="TRADE_DATE,TOTAL_MARKET_CAP,TOTAL_SHARES,CLOSE_PRICE,SECUCODE",
        filter=query,
        pageSize=7000,
        pageNumber=1,
        sortColumns="SECUCODE",
        sortTypes="1",
        source="WEB",
        client="WEB",
    )
    url = BASE + "?" + urlencode(params)
    r = dict(day=d, large=int(large), status="", pages=0, n=0, rows=0, sha="", url=url)
    try:
        with urlopen(
            Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20
        ) as req:
            b = req.read(2000000)
        dest = root / (d + ("_big" if large else "") + ".json.gz")
        with gzip.open(dest, "xb") as f:
            f.write(b)
        data = json.loads(b)
        u = data.get("result") or {}
        values = u.get("data") or []
        r.update(
            sha=sha256(b).hexdigest(),
            status=data.get("message"),
            pages=u.get("pages", 0),
            n=u.get("count", 0),
            rows=len(values),
        )
        if values:
            assert all(x["TRADE_DATE"].startswith(d) for x in values)
    except (OSError, ValueError) as e:
        r["status"] = repr(e)
    print(d, large, r["status"], r["n"], r["pages"], r["rows"])
    return r


def main(root, study):
    guard(root)
    assert seal(study) == PIN8
    dates = sorted({x["asof"] for x in read(study / "choices.csv")})
    trial = [dates[i] for i in [0, 30, 80, 125, 180, 220, 270, 360, 460, 497]]
    with ThreadPoolExecutor(3) as tp:
        rows = list(tp.map(lambda d: get(root, d), trial))
    if any(u["pages"] > 1 for u in rows) or not any(u["rows"] for u in rows):
        rows.extend(get(root, d, True) for d in trial[-2:])
    write(root / "caps.csv", rows)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
