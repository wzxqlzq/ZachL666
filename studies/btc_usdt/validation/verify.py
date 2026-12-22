"""Read-only integrity and coverage check for a specific frozen BTCUSDT download."""

import argparse
import csv
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from bars import MINUTE, read_month


def digest(content):
    return hashlib.sha256(content).hexdigest()


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def timestamp(text):
    return round(datetime.fromisoformat(text).timestamp() * 1000)


def verify(run, expected):
    root = run.resolve()
    manifest = root / "SHA256SUMS"
    check(digest(manifest.read_bytes()) == expected, "manifest SHA-256")
    inventory = set()
    for line in manifest.read_text().splitlines():
        expected_hash, name = line.split("  ", 1)
        p = root / name
        check(
            root in p.resolve().parents and p.resolve() == p and p.stat().st_nlink == 1,
            name,
        )
        check(digest(p.read_bytes()) == expected_hash, name)
        inventory.add(name)
    data = root / "data"
    actual = {str(p.relative_to(root)) for p in data.rglob("*") if p.is_file()}
    check(actual == {x for x in inventory if x.startswith("data/")}, "unexpected file")
    report = json.loads((root / "quality.json").read_text())
    end = timestamp(report["cutoff_exclusive"])
    times = []
    for month in report["1m"]["months"]:
        key = month["month"]
        frame = read_month(data, key)
        a = np.array(
            [col.to_physical().cast(pl.Int64).to_numpy() for col in frame], dtype="<i8"
        )
        check(digest(a.tobytes()) == month["int64_sha256"], f"decoded data {key}")
        check(len(frame) == month["rows"], f"rows {key}")
        times.append(a[0].copy())
    series = {"1m": np.concatenate(times)}
    for spec in ["1d", "1h", "mark-15m"]:
        df = pl.read_parquet(data / f"BTCUSDT-{spec}.parquet")
        check(df.null_count().sum_horizontal().item() == 0, f"null {spec}")
        series[spec] = df["open_time"].to_physical().to_numpy()
    for label, step in [("1m", 1), ("1h", 60), ("1d", 1440), ("mark-15m", 15)]:
        period = step * MINUTE
        t = series[label]
        info = report[label]
        check(
            len(t) == info["rows"]
            and t[0] == timestamp(info["first"])
            and t[-1] == timestamp(info["last"]),
            f"bounds {label}",
        )
        check(
            (np.diff(t) > 0).all()
            and (t % period == 0).all()
            and t[-1] + period <= end,
            f"invalid time grid {label}",
        )
        absent = (end // period - t[0] // period) - len(t)
        check(absent == info["absent"], label)
        if label in {"1m", "mark-15m"}:
            kind = "klines" if label == "1m" else "markPriceKlines"
            missing = np.concatenate(
                [
                    np.arange(lo + period, hi, period)
                    for lo, hi in zip(
                        t[:-1][np.diff(t) > period],
                        t[1:][np.diff(t) > period],
                        strict=True,
                    )
                ]
                + [np.arange(t[-1] + period, end // period * period, period)]
            )
            reported = [
                ts
                for gap in report["gaps"]
                if gap["kind"] == kind
                for ts in range(
                    timestamp(gap["start"]), timestamp(gap["end"]) + 1, period
                )
            ]
            check(np.array_equal(missing, reported), f"unreported gaps {label}")
        print(label, len(t), "absent", absent)
    with (data / "BTCUSDT-funding.csv").open() as f:
        rows = list(csv.DictReader(f))
    t = np.array([timestamp(row["funding_time"]) for row in rows])
    check(
        len(t) == report["funding"]["rows"]
        and t[0] == timestamp(report["funding"]["first"])
        and t[-1] == timestamp(report["funding"]["last"])
        and t[-1] < end,
        "funding",
    )
    check(all(Decimal(row["funding_rate"]).is_finite() for row in rows), "funding rate")
    check(np.all(np.abs(np.diff(t) - 480 * MINUTE) < MINUTE), "funding interval")
    print("funding", len(rows), "verified data files", len(actual))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    verify(args.run, args.sha256)
