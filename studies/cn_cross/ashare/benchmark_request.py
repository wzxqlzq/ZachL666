"""Fetch only unauthenticated public CSI index histories for benchmark validation."""

from pathlib import Path
import hashlib
import json
import sys
import requests


def fetch(root, begin, end, mode):
    req = []
    for code in ("H00300", "000300"):
        url = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
        if mode == "xlsx":
            url = "https://www.csindex.com.cn/csindex-home/exportExcel/indexAll/"
        params = dict(indexCode=code, startDate=begin, endDate=end)
        try:
            r = requests.get(url, params=params, timeout=18)
            data = r.content
            path = root / (code + ".bin")
            with path.open("xb") as f:
                f.write(data)
            req.append(
                dict(
                    url=r.url,
                    status=r.status_code,
                    sha=hashlib.sha256(data).hexdigest(),
                    mime=r.headers.get("Content-Type"),
                )
            )
            print(req[-1], len(data), data[:190], data[-120:], flush=True)
        except requests.RequestException as e:
            req.append(dict(url=url, params=params, error=str(e)))
            print(e, flush=True)
    with (root / "benchmark_request.json").open("x") as f:
        json.dump(req, f, indent=2)


if __name__ == "__main__":
    fetch(Path(sys.argv[1]), *sys.argv[2:])
