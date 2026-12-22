"""Independently re-query the dates where official interval bars differ from 1m rollups."""

import argparse
from datetime import datetime, UTC
import json
from pathlib import Path
import sys

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from bars import MINUTE, NAMES, as_frame, decode
from binance_um import Source, DAY, dump, integers, ms, sha, require
from download import check_aggregates, rollup


def physical(frame):
    return np.array(
        [s.to_physical().cast(pl.Int64).to_numpy() for s in frame], dtype="<i8"
    )


def review(run, out, pin):
    require(sha((run / "SHA256SUMS").read_bytes()) == pin, "manifest")
    hashes = {
        name: h
        for h, name in (
            line.split("  ") for line in (run / "SHA256SUMS").read_text().splitlines()
        )
    }

    def checked(name):
        payload = (run / name).read_bytes()
        require(sha(payload) == hashes[name], name)
        return payload

    report = json.loads(checked("quality.json"))
    src = Source(out)
    periods = {"1d": DAY, "1h": 60 * MINUTE}
    days = sorted(
        {
            item["time"][:10]
            for label in periods
            for item in report[label]["differences"]
        }
    )
    official = {
        label: physical(pl.read_parquet(checked(f"data/BTCUSDT-{label}.parquet")))
        for label in periods
    }

    def get_day(day):
        start = ms(datetime.fromisoformat(day).replace(tzinfo=UTC))
        return start, integers(src.rest("klines", "1m", start, start + DAY))

    results = []
    revised = []
    for day, (start, latest) in zip(days, src.pool.map(get_day, days), strict=True):
        base = decode(checked(f"data/1m/{day[:7]}.npy.xz"))
        base = base[:, (base[0] >= start) & (base[0] < start + DAY)]
        only_old = np.setdiff1d(base[0], latest[0])
        common, idx, idy = np.intersect1d(base[0], latest[0], return_indices=True)
        fields = np.any(base[:, idx] != latest[:, idy], axis=1)
        changes = np.any(base[:, idx] != latest[:, idy], axis=0)
        changed = common[changes]
        updated = latest[:, ~np.isin(latest[0], common[~changes])]
        if updated.shape[1]:
            revised.append(updated)
        x = dict(
            date=day,
            missing_from_api=only_old.tolist(),
            api_rows=latest.shape[1],
            different_row_count=len(changed),
            extra_rows=updated.shape[1] - len(changed),
            changed_fields=[
                name for name, flag in zip(NAMES, fields, strict=True) if flag
            ],
        )
        for label, step in periods.items():
            data = official[label]
            candles = data[:, (data[0] >= start) & (data[0] < start + DAY)]
            for which, source in [("stored", base), ("api", latest)]:
                grouped, n = rollup(source, step)
                if step == DAY:
                    grouped[6] *= 1000
                x[which + "_" + label] = check_aggregates(candles, grouped, n)
        results.append(x)
        print(
            day,
            x["different_row_count"],
            x["changed_fields"],
            *[len(x[k]) for k in ("stored_1h", "api_1h", "stored_1d", "api_1d")],
            flush=True,
        )
    if revised:
        different = as_frame(np.hstack(revised))
        different.write_parquet(out / "rest_variants.parquet")
    dump(out / "review.json", dict(manifest_sha256=pin, dates=results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    review(args.run, args.output_dir, args.sha256)
