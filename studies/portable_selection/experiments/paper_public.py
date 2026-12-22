"""Private capture of public raw prices for the paper book. No credentials."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date
from zoneinfo import ZoneInfo
import sys
import time
import threading
import requests
from .common import guard, ROOT, read, dump, write, PIT_SHA
from studies.manage import digest
from vnpy_research.universe import CSI

local = threading.local()


def fetch(task):
    path, url = task
    if not hasattr(local, "http"):
        local.http = requests.Session()
    for _trial in range(2):
        try:
            res = local.http.get(url, timeout=9)
            res.raise_for_status()
            if not res.content:
                raise ValueError("empty")
            with path.open("xb") as f:
                f.write(res.content)
            return dict(file=path.name, url=url, sha256=digest(path), error="")
        except (ValueError, requests.RequestException) as e:
            err = str(e)
            time.sleep(0.5)
    return dict(file=path.name, url=url, sha256="", error=err)


def run(root, storage, data, until):
    guard(root)
    capture(root, storage, data, until)


def capture(root, storage, data, until, anchor="2026-12-16"):
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    assert "2026-12-16" < until <= now.date().isoformat() and (
        until < now.date().isoformat() or now.hour >= 16
    )
    assert (
        storage.resolve() == ROOT.resolve()
        and digest(data / "manifest.json") == PIT_SHA
    )
    assert date.fromisoformat(until).isoformat() == until
    codes = sorted(
        ("sh" if x["symbol"].endswith(".SSE") else "sz") + x["ticker"]
        for x in read(data / "CN_membership.csv")
        if x["effective"] == "2026-12-14"
    )
    assert len(codes) == len(set(codes)) == 300
    dump(root / "request.json", dict(at=str(now), asof=until, anchor=anchor))
    raw = root / "public"
    raw.mkdir()
    tasks = [(raw / "000300cons.xls", CSI)]
    count = max(10, (date.fromisoformat(until) - date.fromisoformat(anchor)).days + 3)
    for code in ["sh000300", *codes]:
        tasks.extend(
            [
                (
                    raw / (code + ".sina"),
                    f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={code}&scale=240&ma=no&datalen={count}",
                ),
                (
                    raw / (code + ".tencent"),
                    f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={code},day,{anchor},{until},{count},",
                ),
            ]
        )
    rows = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, x in enumerate(pool.map(fetch, tasks)):
            rows.append(x)
            if i % 60 == 0:
                print(i, sum(bool(t["error"]) for t in rows))
    write(root / "sources.csv", rows)
    print("complete", len(rows), sum(bool(t["error"]) for t in rows))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:4]), sys.argv[4])
