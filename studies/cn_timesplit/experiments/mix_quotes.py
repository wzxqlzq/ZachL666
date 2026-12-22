"""Public daily prices. Isolated raw responses and dated constituency check."""

from concurrent.futures import ThreadPoolExecutor
import sys
import time
import threading
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo
from zipfile import ZipFile, ZIP_DEFLATED
import requests
from vnpy_research.universe import CSI
from .base import REF, ROOT, load, write, dump

LOCAL = threading.local()
TZ = ZoneInfo("Asia/Shanghai")


def code(symbol):
    return ("sh" if symbol.endswith(".SSE") else "sz") + symbol[:6]


def get(task):
    name, url = task
    if not hasattr(LOCAL, "session"):
        LOCAL.session = requests.Session()
    for _ in range(3):
        try:
            data = LOCAL.session.get(url, timeout=8)
            data.raise_for_status()
            if name != "members.xls":
                data.json()
            return name, url, data.content, ""
        except (requests.RequestException, ValueError) as e:
            error = str(e)
            time.sleep(1)
    return name, url, b"", error


def capture(root, previous, today):
    now = datetime.now(TZ)
    assert (
        date.fromisoformat(today).weekday() < 5
        and previous < today <= now.date().isoformat()
    )
    assert today < now.date().isoformat() or now.hour >= 16
    assert root.resolve().parent == ROOT.resolve()
    names = sorted(load(REF / "live/feed.json")["names"])
    assert len(names) == 300
    dump(root / "request.json", dict(start=previous, day=today, at=now.isoformat()))
    tasks = [("members.xls", CSI)]
    for c in ["sh000300", *map(code, names)]:
        tasks.append(
            (
                c + ".sina",
                "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol="
                + c
                + "&scale=240&ma=no&datalen=10",
            )
        )
        tasks.append(
            (
                c + ".tencent",
                f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={c},day,{previous},{today},10,",
            )
        )
    records = []
    with (
        ThreadPoolExecutor(max_workers=4) as pool,
        ZipFile(root / "prices.zip", "x", ZIP_DEFLATED) as z,
    ):
        for name, url, data, error in pool.map(get, tasks):
            if data:
                z.writestr(name, data)
            records.append(
                dict(name=name, url=url, sha256=sha256(data).hexdigest(), error=error)
            )
            if len(records) % 100 == 0:
                print(len(records), sum(bool(r["error"]) for r in records), flush=True)
    write(root / "sources.csv", records)
    assert len(records) == 603 and not any(r["error"] for r in records)


if __name__ == "__main__":
    capture(Path(sys.argv[1]), *sys.argv[2:])
