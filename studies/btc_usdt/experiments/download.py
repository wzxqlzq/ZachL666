"""Download historical USD-M BTCUSDT data into one fresh, explicitly supplied run."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import io
import json
from pathlib import Path
import shutil
import sys

import numpy as np
import polars as pl
import requests

from bars import MINUTE, NAMES, SCALES, DAILY_SCALES, as_frame, encode, decode
from binance_um import Source, DAY, SYMBOL, dump, integers, ms, require, sha, utc


def months(start, stop):
    while start < stop:
        dt = datetime.fromtimestamp(start / 1000, UTC)
        next_month = ms(
            datetime(dt.year + (dt.month == 12), dt.month % 12 + 1, 1, tzinfo=UTC)
        )
        end = min(next_month, stop)
        yield start, end, start >= 1577836800000 and end == next_month
        start = end


def first_open(src, kind, interval):
    return src.api(kind, symbol=SYMBOL, interval=interval, startTime=0, limit=1)[0][0]


def funding(src, end):
    values = []
    start = 1564617600000  # 2019-08-01, before inception. startTime=0 means recent on this endpoint.
    while start < end:
        rows = src.api(
            "fundingRate", symbol=SYMBOL, startTime=start, endTime=end - 1, limit=1000
        )
        if not rows:
            break
        require(
            all(
                r["symbol"] == SYMBOL and start <= r["fundingTime"] < end for r in rows
            ),
            "funding range",
        )
        values.extend(rows)
        start = rows[-1]["fundingTime"] + 1
        if len(rows) < 1000:
            break
    require(values and values[0]["fundingTime"] == 1568102400000, "funding start")
    f = pl.from_dicts(values, infer_schema_length=None).select(
        pl.col("fundingTime").cast(pl.Datetime("ms", "UTC")).alias("funding_time"),
        pl.col("fundingRate").cast(pl.Decimal(20, 8)).alias("funding_rate"),
        pl.col("markPrice")
        .replace("", None)
        .cast(pl.Decimal(20, 8))
        .alias("mark_price"),
    )
    t = f["funding_time"].to_physical().to_numpy()
    require(
        np.all(np.diff(t) > 0) and f["funding_rate"].null_count() == 0, "funding order"
    )
    interval = 8 * 60 * MINUTE
    off = [
        {"previous": utc(a), "next": utc(b)}
        for a, b in zip(t[:-1], t[1:], strict=True)
        if abs(int(b - a) - interval) > MINUTE
    ]
    require(0 < end - t[-1] <= interval + MINUTE, "stale funding")
    return f, dict(
        rows=len(f),
        first=utc(t[0]),
        last=utc(t[-1]),
        irregular_intervals=off,
        missing_mark_prices=f["mark_price"].null_count(),
    )


def parquet(df):
    buffer = io.BytesIO()
    df.write_parquet(buffer, compression="zstd", compression_level=8)
    data = buffer.getvalue()
    require(pl.read_parquet(io.BytesIO(data)).equals(df), "parquet round trip")
    return data


def rollup(a, step):
    t = (a[0] // step) * step
    start = np.r_[0, np.where(np.diff(t))[0] + 1]
    end = np.r_[start[1:], len(t)]
    b = np.array(
        [
            t[start],
            a[1, start],
            np.maximum.reduceat(a[2], start),
            np.minimum.reduceat(a[3], start),
            a[4, end - 1],
            *(np.add.reduceat(x, start) for x in a[5:]),
        ],
        dtype="<i8",
    )
    return b, end - start


def check_aggregates(contract, minutes, counts):
    by_time = dict(zip(minutes[0], range(minutes.shape[1]), strict=True))
    differences = []
    for i, t in enumerate(contract[0]):
        j = by_time.get(t)
        if j is None:
            differences.append({"time": utc(t), "absent": True})
        else:
            unequal = np.where(contract[:, i] != minutes[:, j])[0]
            if len(unequal):
                differences.append(
                    dict(
                        time=utc(t),
                        minute_rows=int(counts[j]),
                        fields=[NAMES[k] for k in unequal],
                    )
                )
    return differences


def fetch_month(src, kind, interval, step, spec):
    start, end, monthly = spec
    df = src.fetch(kind, interval, step, start, end, monthly)
    a = integers(df, mark=kind == "markPriceKlines")
    require(len(df) > 0, f"missing month {utc(start)}")
    return a


def get_series(src, kind, interval, step, start, end):
    # Allow several months to be in flight, never buffer the full uncompressed history.
    specs = list(months(start, end))
    with ThreadPoolExecutor(3) as workers:

        def job(spec):
            return workers.submit(fetch_month, src, kind, interval, step, spec)

        queue = list(map(job, specs[:3]))
        for i, spec in enumerate(specs):
            a = queue.pop(0).result()
            if i + 3 < len(specs):
                queue.append(job(specs[i + 3]))
            yield utc(spec[0])[:7], a


def store_bars(src, end, files, report):
    start = first_open(src, "klines", "1m")
    require(start == 1567965420000, f"check inception {start}")
    month_stats, daily, day_counts, hourly, hour_counts = [], [], [], [], []
    for key, a in get_series(src, "klines", "1m", MINUTE, start, end):
        path = f"1m/{key}.npy.xz"
        files[path] = encode(a)
        decoded = decode(files[path])
        require(np.array_equal(a, decoded), "storage mismatch")
        frame = as_frame(decoded)
        for i, name in enumerate(NAMES):
            require(
                np.array_equal(
                    frame[name].to_physical().cast(pl.Int64).to_numpy(), a[i]
                ),
                f"decimal mismatch {name}",
            )
        d, n = rollup(a, DAY)
        daily.append(d)
        day_counts.append(n)
        h, n = rollup(a, 60 * MINUTE)
        hourly.append(h)
        hour_counts.append(n)
        stats = dict(
            month=key,
            rows=a.shape[1],
            first=utc(a[0, 0]),
            last=utc(a[0, -1]),
            zero_volume=int((a[5] == 0).sum()),
            int64_sha256=sha(a.tobytes()),
            compressed_bytes=len(files[path]),
        )
        month_stats.append(stats)
        print("1m", key, stats["rows"], stats["compressed_bytes"], flush=True)
    total = sum(x["rows"] for x in month_stats)
    report["1m"] = dict(
        rows=total,
        first=month_stats[0]["first"],
        last=month_stats[-1]["last"],
        absent=(end - start) // MINUTE - total,
        zero_volume=sum(x["zero_volume"] for x in month_stats),
        months=month_stats,
    )
    for label, step, parts, counts in [
        ("1d", DAY, daily, day_counts),
        ("1h", 60 * MINUTE, hourly, hour_counts),
    ]:
        # Keep the exchange's own higher intervals, even when minute history is sparse.
        begin, stop = start // step * step, end // step * step
        specs = [
            (t, min(t + 1500 * step, stop)) for t in range(begin, stop, 1500 * step)
        ]

        def page(period, interval=label):
            return src.rest("klines", interval, *period)

        df = pl.concat(list(src.pool.map(page, specs)))
        scales = DAILY_SCALES if label == "1d" else SCALES
        a = integers(df, scales=scales)
        require(
            np.all(a[0] % step == 0)
            and np.all(np.diff(a[0]) > 0)
            and a[0, 0] == begin
            and a[0, -1] == stop - step,
            f"{label} boundaries",
        )
        require(
            (df["close_time"].cast(pl.Int64).to_numpy() == a[0] + step - 1).all(), label
        )
        combined = np.hstack(parts)
        combined[6] *= 10 ** (scales[6] - SCALES[6])
        differences = check_aggregates(a, combined, np.concatenate(counts))
        report[label] = dict(
            rows=a.shape[1],
            first=utc(a[0, 0]),
            last=utc(a[0, -1]),
            absent=(stop - begin) // step - a.shape[1],
            differences=differences,
        )
        files[f"BTCUSDT-{label}.parquet"] = parquet(as_frame(a, scales))
        print(label, a.shape[1], "differences", len(differences), flush=True)


def store_marks(src, end, files, report):
    step = 15 * MINUTE
    start = first_open(src, "markPriceKlines", "15m")
    stop = end // step * step
    require(start == 1577101500000, f"mark inception {start}")
    chunks = []
    for key, array in get_series(src, "markPriceKlines", "15m", step, start, stop):
        chunks.append(array)
        if key.endswith("-12"):
            print("markPrice", key, flush=True)
    a = np.hstack(chunks)
    frame = pl.DataFrame(
        {
            "open_time": pl.Series(a[0]).cast(pl.Datetime("ms", "UTC")),
            **{
                name: (pl.Series(col).cast(pl.Decimal(30, 8)) / 100000000).cast(
                    pl.Decimal(20, 8)
                )
                for name, col in zip(NAMES[1:5], a[1:], strict=True)
            },
        }
    )
    for i, s in enumerate(frame):
        require(
            np.array_equal(s.to_physical().cast(pl.Int64).to_numpy(), a[i]),
            "mark round trip",
        )
    files["BTCUSDT-mark-15m.parquet"] = parquet(frame)
    report["mark-15m"] = dict(
        rows=a.shape[1],
        first=utc(a[0, 0]),
        last=utc(a[0, -1]),
        absent=(stop - start) // step - a.shape[1],
    )


def main(out, until):
    meta = json.loads((out / "run.json").read_text())
    require(
        meta["study"] == "btc_usdt"
        and meta["purpose"] == "general"
        and out.resolve()
        == Path(__file__).resolve().parents[3] / "results" / "btc_usdt" / meta["run"],
        "explicit new-run btc_usdt directory required",
    )
    (out / "code").mkdir()
    study = Path(__file__).resolve().parents[1]
    for folder in ["experiments", "validation"]:
        shutil.copytree(study / folder, out / "code" / folder)
    for file in [study / "README.md", study.parent / "manage.py"]:
        shutil.copy2(file, out / "code")
    src = Source(out)
    now = src.api("time")["serverTime"]
    end = ms(datetime.fromisoformat(until)) if until else now // MINUTE * MINUTE
    require(end <= now and end % MINUTE == 0, "invalid cutoff")
    dump(
        out / "config.json",
        dict(
            command=sys.argv,
            python=sys.version,
            polars=pl.__version__,
            numpy=np.__version__,
            requests=requests.__version__,
            symbol=SYMBOL,
            market="Binance USD-M perpetual",
            server_time=utc(now),
            cutoff_exclusive=utc(end),
        ),
    )
    report = {"cutoff_exclusive": utc(end)}
    files = {}
    f, report["funding"] = funding(src, end)
    files["BTCUSDT-funding.csv"] = f.write_csv().encode()
    print("funding", report["funding"], flush=True)
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(fn, src, end, files, report) for fn in (store_bars, store_marks)
        ]
        for job in jobs:
            job.result()
    src.pool.shutdown()
    src.log.close()
    report["gaps"] = sorted(src.missing, key=lambda r: (r["kind"], r["start"]))
    report["verified_zip_files"] = sum(
        "verified" in json.loads(s)
        for s in (out / "sources.jsonl").read_text().splitlines()
    )
    report["data_bytes"] = sum(map(len, files.values()))
    dump(out / "quality.json", report)
    print("bytes", report["data_bytes"], flush=True)
    require(
        shutil.disk_usage(out).free > report["data_bytes"] + 3 * 1024**2,
        "insufficient free space for verified files",
    )
    (out / "data" / "1m").mkdir(parents=True)
    for name, data in files.items():
        p = out / "data" / name
        with p.open("xb") as stream:
            stream.write(data)
        require(sha(p.read_bytes()) == sha(data), name)
        p.chmod(0o400)
    with (out / "SHA256SUMS").open("x") as sums:
        for p in sorted(out.rglob("*")):
            if p.is_file() and p.name not in {"SHA256SUMS", "download.log"}:
                print(sha(p.read_bytes()), " " + str(p.relative_to(out)), file=sums)
    print("OK", out, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--until", help="Exclusive UTC cutoff, e.g. 2026-12-22T13:00:00Z"
    )
    args = parser.parse_args()
    main(args.output_dir, args.until)
