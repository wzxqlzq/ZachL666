"""Reconstruct a missing 15m mark only from a complete finer series, without modifying source files."""

import argparse
import json
from datetime import datetime
from pathlib import Path
import sys

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from binance_um import MINUTE, Source, integers, dump, require, sha, utc


def main(review, out):
    raw = review.read_bytes()
    require(
        sha(raw) == "e14606efc3dbd1a1e0362f2e97e8a36e73d0d8c3f40e2c14e5958c730b3a3f49",
        "review hash",
    )
    src = Source(out)
    notes = []
    supplements = []
    for item in json.loads(raw):
        g = item["gap"]
        if g["kind"] != "markPriceKlines":
            continue
        start = round(datetime.fromisoformat(g["start"]).timestamp() * 1000)
        stop = start + 15 * MINUTE
        require(g["count"] == 1, "expected isolated gap")
        sources = [("REST", 1, item["one_minute"])]
        for step in [1, 3, 5]:
            label = f"{step}m"
            df = src.archive(g["kind"], label, utc(start)[:10])
            if df is not None:
                sources.append(
                    (
                        "daily",
                        step,
                        [row for row in df.rows() if start <= int(row[0]) < stop],
                    )
                )
            if step > 1:
                frame = src.rest(g["kind"], label, start, stop)
                sources.append(
                    ("REST", step, frame.rows() if frame is not None else [])
                )
        candidates = []
        for source, step, rows in sources:
            complete = [int(r[0]) for r in rows] == list(
                range(start, stop, MINUTE * step)
            ) and all(int(r[6]) == int(r[0]) + step * MINUTE - 1 for r in rows)
            notes.append(
                dict(
                    start=utc(start),
                    source=source,
                    minutes=step,
                    count=len(rows),
                    complete=complete,
                )
            )
            if not complete:
                continue
            from binance_um import FIELDS

            a = integers(
                pl.DataFrame(
                    rows,
                    schema=dict.fromkeys(FIELDS, pl.String),
                    orient="row",
                    strict=False,
                ),
                True,
            )
            values = [int(a[1, 0]), int(a[2].max()), int(a[3].min()), int(a[4, -1])]
            candidates.append((source, step, values))
        print(utc(start), candidates, flush=True)
        if candidates:
            source, step, values = candidates[0]
            require(
                all(c[2] == values for c in candidates), "inconsistent reconstruction"
            )
            supplements.append(
                [
                    utc(start),
                    *[f"{x // 100000000}.{x % 100000000:08d}" for x in values],
                    f"{source} {step}m",
                    str(len(candidates)),
                ]
            )
    dump(out / "evidence.json", dict(input_sha256=sha(raw), checks=notes))
    if supplements:
        import csv

        with (out / "mark_15m_supplement.csv").open("x") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "open_time",
                    "open",
                    "high",
                    "low",
                    "close",
                    "derived_from",
                    "agreeing_series",
                ]
            )
            writer.writerows(supplements)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    main(args.review, args.output_dir)
