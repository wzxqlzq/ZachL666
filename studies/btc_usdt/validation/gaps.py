"""Investigate missing source candles independently, keeping the original data immutable."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from binance_um import MINUTE, SYMBOL, Source, dump, utc


def review(run, out):
    quality = json.loads((run / "quality.json").read_text())
    src = Source(out)
    details = []
    for gap in quality["gaps"]:
        start = round(datetime.fromisoformat(gap["start"]).timestamp() * 1000)
        kind = gap["kind"]
        interval = "15m" if kind == "markPriceKlines" else "1m"
        step = 15 * MINUTE if interval == "15m" else MINUTE
        stop = start + gap["count"] * step
        item = dict(gap=gap)
        frame = src.archive(kind, interval, utc(start)[:10])
        item["daily_archive"] = (
            None
            if frame is None
            else [row for row in frame.rows() if start <= int(row[0]) < stop]
        )
        if interval == "15m":
            item["one_minute"] = src.api(
                kind,
                symbol=SYMBOL,
                interval="1m",
                startTime=start,
                endTime=stop - 1,
                limit=1500,
            )
        else:
            item["continuous_perpetual"] = src.api(
                "continuousKlines",
                pair=SYMBOL,
                contractType="PERPETUAL",
                interval="1m",
                startTime=start,
                endTime=stop - 1,
                limit=1500,
            )
            item["covering_3m"] = src.api(
                kind,
                symbol=SYMBOL,
                interval="3m",
                startTime=start // (3 * MINUTE) * (3 * MINUTE),
                endTime=stop - 1,
                limit=1500,
            )
        print(item, flush=True)
        details.append(item)
    dump(out / "gap_review.json", details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    review(args.run, args.output_dir)
