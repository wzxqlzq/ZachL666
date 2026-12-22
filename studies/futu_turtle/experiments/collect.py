"""Collect unadjusted-for-dividend OHLC data in an isolated numbered run."""

from pathlib import Path
import hashlib, json, sys, time, requests
from datetime import datetime, timezone

symbols = {
    "US.TSLA": "TSLA",
    "US.NVDA": "NVDA",
    "US.LLY": "LLY",
    "US.AAPL": "AAPL",
    "US.SP500": "^GSPC",
}


def main(run):
    cache = run / "cache"
    cache.mkdir()
    meta = {}
    for name, ticker in symbols.items():
        for tf in ["1d"] if ticker.startswith("^") else ["1h", "1d"]:
            args = dict(
                interval=tf,
                events="div,splits",
                includePrePost="false",
                period1=1734912000 if tf == "1h" else 1672531200,
                period2=1797897600,
            )
            for k in range(4):
                try:
                    url = f"https://query{1 + k % 2}.finance.yahoo.com/v8/finance/chart/{ticker}"
                    r = requests.get(
                        url,
                        params=args,
                        headers={"User-Agent": "Mozilla/5.0"},
                        timeout=22,
                    )
                    r.raise_for_status()
                    data = r.json()["chart"]["result"][0]
                    assert (
                        data["meta"]["symbol"] == ticker
                        and len(data["timestamp"]) > 400
                    )
                    break
                except Exception as exc:
                    print(name, tf, k, exc, flush=True)
                    time.sleep(1 + k)
            else:
                raise RuntimeError((name, tf))
            p = cache / f"{name}.{tf}.json"
            with p.open("xb") as f:
                f.write(r.content)
            meta[p.name] = dict(
                url=r.url,
                sha256=hashlib.sha256(r.content).hexdigest(),
                fetched=datetime.now(timezone.utc).isoformat(),
                count=len(data["timestamp"]),
            )
            print(
                p.name,
                len(data["timestamp"]),
                [
                    datetime.fromtimestamp(
                        data["timestamp"][i], timezone.utc
                    ).isoformat()
                    for i in [0, -1]
                ],
                flush=True,
            )
            time.sleep(0.35)
    (cache / "market_manifest.json").write_text(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
