"""Archive supplemental bars for obsolete tickers only. Contents must be checked before use."""

from pathlib import Path
import urllib.request as u, gzip, json, concurrent.futures as cf, sys, time

root = Path(sys.argv[1])
root.mkdir(exist_ok=True)


def get(arg):
    t, y = arg
    k = "us" + t
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={k},day,{y}-01-01,{y + 1}-12-31,640,"
    try:
        data = u.urlopen(url, timeout=13).read()
        r = json.loads(data)["data"][k].get("day", [])
        print(t, y, len(r), r[0][:3] if r else "", r[-1][:3] if r else "", flush=True)
        if r:
            with gzip.open(root / f"{t}-{y}.gz", "xb") as f:
                f.write(data)
    except Exception as e:
        print(t, y, e, flush=True)
    time.sleep(0.3)


keys = {
    "VMED.OQ": 2013,
    "VMED.N": 2013,
    "WCRX.OQ": 2013,
    "WCRX.N": 2013,
    "MICC.OQ": 2011,
    "NIHD.OQ": 2011,
    "LIFE.OQ": 2013,
    "LIFE.N": 2013,
    "LIFE1.OQ": 2013,
    "GOLD.OQ": 2013,
    "TFCFA.OQ": 2015,
    "FOXA.OQ": 2015,
}
args = [(t, y) for t, e in keys.items() for y in range(2009, e + 1, 2)]
with cf.ThreadPoolExecutor(3) as pool:
    list(pool.map(get, args))
