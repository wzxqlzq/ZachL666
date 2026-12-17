"""Atomic, yearly Parquet partitions; only missing dates are requested on update."""

from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

import duckdb
import polars as pl

from .providers import Quote
from .types import Request


class HistoryStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def directory(self, req: Request) -> Path:
        return self.root / req.rules.code / req.symbol / req.interval

    def read(self, req: Request) -> dict[datetime, Quote]:
        directory = self.directory(req)
        files = [
            str(p)
            for p in directory.glob("*.parquet")
            if str(req.first.year) <= p.stem <= str(req.last.year)
        ]
        if not files:
            return {}
        tz = req.rules.tz
        start = datetime.combine(req.first, time.min, tz)
        end = datetime.combine(req.last + timedelta(days=1), time.min, tz)
        with duckdb.connect(":memory:", config={"threads": "1"}) as conn:
            rows = conn.execute(
                "SELECT stamp, open, high, low, close, volume, dividend, split "
                "FROM read_parquet(?, union_by_name=true) WHERE stamp >= ? AND stamp < ? ORDER BY stamp",
                [files, int(start.timestamp()), int(end.timestamp())],
            ).fetchall()
        result = {}
        for seconds, *values in rows:
            stamp = datetime.fromtimestamp(seconds, tz)
            result[stamp] = Quote(stamp, *values)
        return result

    def merge(self, req: Request, bars: list[Quote]) -> None:
        directory = self.directory(req)
        directory.mkdir(parents=True, exist_ok=True)
        groups: dict[int, list[dict]] = defaultdict(list)
        for bar in bars:
            groups[bar.stamp.year].append(
                {**asdict(bar), "stamp": int(bar.stamp.timestamp())}
            )
        for year, rows in groups.items():
            path = directory / f"{year}.parquet"
            frame = pl.DataFrame(
                rows,
                schema_overrides={
                    column: pl.Float64
                    for column in (
                        "open",
                        "high",
                        "low",
                        "close",
                        "volume",
                        "dividend",
                        "split",
                    )
                },
            )
            if path.exists():
                frame = pl.concat(
                    [pl.read_parquet(path), frame], how="vertical_relaxed"
                )
            frame = frame.unique("stamp", keep="last").sort("stamp")
            with NamedTemporaryFile(dir=directory, delete=False) as temp:
                frame.write_parquet(temp)
            Path(temp.name).replace(path)
